"""Small shared-device demo API. All distances are in metres."""

import math
import os
import sqlite3
import time
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

from flask import Flask, current_app, g, jsonify, render_template, request
from werkzeug.exceptions import HTTPException

AREA_RADIUS_M = 10
STALE_SECONDS = 15
RIDER_STALE_SECONDS = 5
MAX_SPEED_KMH = 100
EARTH_RADIUS_M = 6_371_000
GPS_HISTORY_SECONDS = 60
MAX_REPORT_AGE_SECONDS = 30
MAX_FIX_OFFSET_SECONDS = 5
ZONE_WEEK_SECONDS = 7 * 24 * 60 * 60
RED_ZONE_MIN_INCIDENTS = 3


def distance_m(lat1, lon1, lat2, lon2):
    """Great-circle distance, including across the date line."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2)
         * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(min(1, max(0, a))))


class APIError(Exception):
    def __init__(self, message, code="invalid_input", status=400):
        self.message, self.code, self.status = message, code, status


def db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"], timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def now():
    return current_app.config["CLOCK"]()


def iso(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat().replace("+00:00", "Z")


def number(value, name, lower, upper):
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        raise APIError(f"{name} must be a number.")
    if not math.isfinite(value) or not lower <= value <= upper:
        raise APIError(f"{name} must be between {lower} and {upper}.")
    return float(value)


def coordinates(data):
    return (number(data.get("lat"), "lat", -90, 90),
            number(data.get("lon"), "lon", -180, 180))


def body():
    data = request.get_json()
    if not isinstance(data, dict):
        raise APIError("Expected a JSON object.")
    return data


def captured_time(value, name="captured_at"):
    if not isinstance(value, str):
        raise APIError(f"{name} must be an ISO 8601 timestamp with a timezone.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError()
        timestamp = parsed.timestamp()
    except (ValueError, OverflowError):
        raise APIError(f"{name} must be an ISO 8601 timestamp with a timezone.") from None
    if timestamp < 0 or timestamp > now() + 2:
        raise APIError(f"{name} is invalid or more than 2 seconds in the future.")
    # Tolerate small phone/server clock skew without extending freshness.
    return min(timestamp, now())


def device_state(row, timestamp):
    age = None if row["captured_at"] is None else max(0, timestamp - row["captured_at"])
    phone_status = "unavailable" if age is None else ("stale" if age >= STALE_SECONDS else "fresh")
    phone = None if age is None else {
        "lat": row["phone_lat"], "lon": row["phone_lon"],
        "accuracy_m": row["accuracy_m"], "captured_at": iso(row["captured_at"]),
        "age_seconds": age, "source": row["phone_source"],
    }
    if row["mode"] == "manual":
        position = {"lat": row["manual_lat"], "lon": row["manual_lon"], "source": "manual"}
        status = "manual"
    else:
        position = phone
        status = phone_status
    return {"id": "demo-1", "mode": row["mode"], "status": status,
            "position": position, "phone": phone, "phone_status": phone_status,
            "can_report": status in ("fresh", "manual"), "stale_after_seconds": STALE_SECONDS}


def rider_state(row, timestamp):
    age = None if row["updated_at"] is None else max(0, timestamp - row["updated_at"])
    return {"speed_kmh": row["speed_kmh"], "updated_at": None if age is None else iso(row["updated_at"]),
            "age_seconds": age, "fresh": age is not None and age < RIDER_STALE_SECONDS,
            "stale_after_seconds": RIDER_STALE_SECONDS}


def brake_zone(connection, timestamp):
    """The nearest red zone containing the shared device position."""
    device = device_state(connection.execute("SELECT * FROM device WHERE id=1").fetchone(), timestamp)
    if not device["can_report"]:
        return None
    position = device["position"]
    zones = []
    for area in active_areas(connection, timestamp):
        distance = distance_m(position["lat"], position["lon"], area["lat"], area["lon"])
        if area["status"] == "red" and distance <= AREA_RADIUS_M + 1e-7:
            zones.append((distance, area))
    if not zones:
        return None
    area = min(zones, key=lambda zone: zone[0])[1]
    return {"area_id": area["id"], "status": area["status"]}


def effective_position(connection, timestamp):
    state = device_state(connection.execute("SELECT * FROM device WHERE id = 1").fetchone(), timestamp)
    if not state["can_report"]:
        raise APIError("Phone location is stale or unavailable. Refresh it or select a test location.",
                       "location_unavailable", 409)
    return state["position"]


def report_position(connection, received_at, detected_at, *, allow_last_saved=False):
    """Use historical phone fixes for timestamped events; preserve manual/legacy behavior."""
    device = connection.execute("SELECT * FROM device WHERE id=1").fetchone()
    if device["mode"] == "manual" or detected_at is None:
        return {**effective_position(connection, received_at),
                "method": "manual" if device["mode"] == "manual" else "arrival"}
    source = device["phone_source"]
    before = connection.execute(
        "SELECT * FROM phone_fixes WHERE source=? AND captured_at<=? ORDER BY captured_at DESC LIMIT 1",
        (source, detected_at)).fetchone()
    after = connection.execute(
        "SELECT * FROM phone_fixes WHERE source=? AND captured_at>=? ORDER BY captured_at LIMIT 1",
        (source, detected_at)).fetchone()
    nearby = [fix for fix in (before, after) if fix is not None
              and abs(fix["captured_at"] - detected_at) <= MAX_FIX_OFFSET_SECONDS]
    if not nearby:
        if allow_last_saved and source == "phone" and device["captured_at"] is not None:
            return {"lat": device["phone_lat"], "lon": device["phone_lon"],
                    "source": source, "method": "last_saved",
                    "fix_offset_seconds": abs(device["captured_at"] - detected_at),
                    "accuracy_m": device["accuracy_m"]}
        raise APIError("No location fix within 5 seconds of the impact time. Keep phone sharing or the simulated ride active.",
                       "impact_location_unavailable", 409)
    if len(nearby) == 2 and before["captured_at"] < after["captured_at"]:
        fraction = (detected_at - before["captured_at"]) / (after["captured_at"] - before["captured_at"])
        # Shortest longitude arc also handles a crossing of the date line.
        lon_delta = (after["lon"] - before["lon"] + 180) % 360 - 180
        return {"lat": before["lat"] + fraction * (after["lat"] - before["lat"]),
                "lon": (before["lon"] + fraction * lon_delta + 180) % 360 - 180,
                "source": source, "method": "interpolated",
                "fix_offset_seconds": max(detected_at - before["captured_at"], after["captured_at"] - detected_at),
                "accuracy_m": max(before["accuracy_m"], after["accuracy_m"])}
    fix = min(nearby, key=lambda row: abs(row["captured_at"] - detected_at))
    offset = abs(fix["captured_at"] - detected_at)
    return {"lat": fix["lat"], "lon": fix["lon"], "source": source,
            "method": "exact" if offset == 0 else "nearest", "fix_offset_seconds": offset,
            "accuracy_m": fix["accuracy_m"]}


def active_areas(connection, timestamp):
    """Use rolling counts and keep areas red at their last report visible for one extra week."""
    cutoff = timestamp - ZONE_WEEK_SECONDS
    rows = connection.execute(
        """
        WITH activity AS (
            SELECT area_id, MAX(created_at) AS last_report,
                   SUM(created_at > :cutoff) AS recent_count
            FROM incidents
            WHERE created_at > :expiry
            GROUP BY area_id
        )
        SELECT areas.*, recent_count,
               CASE WHEN recent_count = 0 THEN (
                   SELECT COUNT(*) FROM incidents
                   WHERE area_id = areas.id
                     AND created_at > last_report - :week
                     AND created_at <= last_report
               ) ELSE 0 END AS count_at_last_report
        FROM activity JOIN areas ON areas.id = activity.area_id
        ORDER BY areas.id
        """,
        {"cutoff": cutoff, "expiry": cutoff - ZONE_WEEK_SECONDS, "week": ZONE_WEEK_SECONDS},
    )
    areas = []
    for row in rows:
        count = row["recent_count"]
        if count == 0 and row["count_at_last_report"] < RED_ZONE_MIN_INCIDENTS:
            continue
        areas.append({"id": row["id"], "lat": row["lat"], "lon": row["lon"],
                      "radius_m": AREA_RADIUS_M, "incident_count": count,
                      "status": "red" if count >= RED_ZONE_MIN_INCIDENTS else "yellow",
                      "created_at": iso(row["created_at"])})
    return areas


def backup_before_location_upgrade(connection, database):
    """Keep a consistent pre-migration snapshot, atomically, alongside the database."""
    required = {"incidents": {"detected_at", "location_method"},
                "device": {"phone_source"}, "phone_fixes": {"source"}}
    needs_upgrade = False
    for table, expected in required.items():
        columns = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
        needs_upgrade |= bool(columns) and not expected <= columns
    target = Path(str(database) + ".before-impact-time.sqlite3")
    if not needs_upgrade or target.exists():
        return
    fd, temporary = tempfile.mkstemp(dir=target.parent, suffix=".sqlite3")
    os.close(fd)
    try:
        with closing(sqlite3.connect(temporary)) as backup:
            connection.backup(backup)
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    app_js_version = sha256(Path(app.static_folder, "app.js").read_bytes()).hexdigest()[:16]
    app.config.from_mapping(DATABASE=os.environ.get("DATABASE_PATH", str(Path(app.instance_path) / "hazards.sqlite3")),
                            CLOCK=time.time, MAX_CONTENT_LENGTH=16_384)
    if test_config:
        app.config.update(test_config)
    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)

    @app.teardown_appcontext
    def close_db(error):
        connection = g.pop("db", None)
        if connection is not None:
            connection.close()  # Rolls back any incomplete transaction.

    with app.app_context():
        connection = db()
        backup_before_location_upgrade(connection, app.config["DATABASE"])
        connection.executescript(Path(__file__).with_name("schema.sql").read_text())
        # Additive migration for databases created before impact-time positioning.
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(incidents)")}
        if "detected_at" not in columns:
            connection.execute("ALTER TABLE incidents ADD COLUMN detected_at REAL")
        if "location_method" not in columns:
            connection.execute("ALTER TABLE incidents ADD COLUMN location_method TEXT NOT NULL DEFAULT 'arrival'")
        for table, column in (("device", "phone_source"), ("phone_fixes", "source")):
            columns = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
            if column not in columns:
                connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT NOT NULL DEFAULT 'phone'")
        # A new server session requires a new phone fix or explicit test selection.
        connection.execute("UPDATE device SET mode='phone', phone_lat=NULL, phone_lon=NULL, "
                           "accuracy_m=NULL, captured_at=NULL, manual_lat=NULL, manual_lon=NULL, phone_source='phone' WHERE id=1")
        connection.execute("DELETE FROM phone_fixes")
        connection.commit()

    @app.errorhandler(APIError)
    def api_error(error):
        return jsonify(error={"code": error.code, "message": error.message}), error.status

    @app.errorhandler(HTTPException)
    def http_error(error):
        if request.path.startswith("/api/"):
            return jsonify(error={"code": error.name.lower().replace(" ", "_"),
                                  "message": error.description}), error.code
        return error

    @app.after_request
    def no_cached_state(response):
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/")
    def index():
        return render_template("index.html", area_radius_m=AREA_RADIUS_M, app_js_version=app_js_version), {
            "Cache-Control": "no-cache",
        }

    @app.get("/api/state")
    def state():
        connection = db()
        # Read device, counts and areas from one consistent snapshot.
        connection.execute("BEGIN")
        timestamp = now()
        device = device_state(connection.execute("SELECT * FROM device WHERE id=1").fetchone(), timestamp)
        rider = rider_state(connection.execute("SELECT * FROM rider WHERE id=1").fetchone(), timestamp)
        areas = active_areas(connection, timestamp)
        totals = {colour: sum(a["status"] == colour for a in areas) for colour in ("yellow", "red")}
        unlocated = connection.execute(
            "SELECT COUNT(*) FROM unlocated_impacts WHERE created_at>?",
            (timestamp - ZONE_WEEK_SECONDS,)).fetchone()[0]
        incidents = sum(area["incident_count"] for area in areas) + unlocated
        connection.commit()
        return jsonify(server_time=iso(timestamp), device=device, rider=rider, areas=areas,
                       totals={"areas": len(areas), "incidents": incidents, "unlocated": unlocated, **totals})

    @app.post("/api/device/location")
    def location():
        data = body()
        lat, lon = coordinates(data)
        accuracy = number(data.get("accuracy_m"), "accuracy_m", 0, 40_100_000)
        source = data.get("source", "phone")
        if source not in ("phone", "simulated"):
            raise APIError("Location source must be phone or simulated.")
        captured = captured_time(data.get("captured_at"))
        connection = db()
        connection.execute("BEGIN IMMEDIATE")
        old = connection.execute("SELECT captured_at, phone_source FROM device WHERE id=1").fetchone()
        if old["captured_at"] is not None and captured <= old["captured_at"]:
            raise APIError("This phone fix is not newer than the stored fix.", "old_location", 409)
        # Never interpolate a simulated journey with a real phone's GPS points.
        if source != old["phone_source"]:
            connection.execute("DELETE FROM phone_fixes")
        connection.execute("UPDATE device SET phone_lat=?, phone_lon=?, accuracy_m=?, captured_at=?, phone_source=? WHERE id=1",
                           (lat, lon, accuracy, captured, source))
        connection.execute("INSERT INTO phone_fixes (captured_at, lat, lon, accuracy_m, source) VALUES (?, ?, ?, ?, ?)",
                           (captured, lat, lon, accuracy, source))
        connection.execute("DELETE FROM phone_fixes WHERE captured_at<?", (now() - GPS_HISTORY_SECONDS,))
        device = device_state(connection.execute("SELECT * FROM device WHERE id=1").fetchone(), now())
        connection.commit()
        return jsonify(device=device)

    @app.post("/api/rider/speed")
    def rider_speed():
        # The rider firmware has no real-time clock, so the server stamps the reading on arrival.
        speed = number(body().get("speed_kmh"), "speed_kmh", 0, MAX_SPEED_KMH)
        connection = db()
        timestamp = now()
        connection.execute("UPDATE rider SET speed_kmh=?, updated_at=? WHERE id=1", (speed, timestamp))
        rider = rider_state(connection.execute("SELECT * FROM rider WHERE id=1").fetchone(), timestamp)
        # The firmware has no GPS: tell it whether the shared device position is in a brake zone.
        zone = brake_zone(connection, timestamp)
        connection.commit()
        return jsonify(rider=rider, zone=zone)

    @app.put("/api/device/mode")
    def mode():
        data = body()
        connection = db()
        if data.get("mode") == "manual":
            lat, lon = coordinates(data)
            connection.execute("UPDATE device SET mode='manual', manual_lat=?, manual_lon=? WHERE id=1", (lat, lon))
        elif data.get("mode") == "phone":
            connection.execute("UPDATE device SET mode='phone' WHERE id=1")
        else:
            raise APIError("mode must be phone or manual.")
        device = device_state(connection.execute("SELECT * FROM device WHERE id=1").fetchone(), now())
        connection.commit()
        return jsonify(device=device)

    @app.post("/api/hazards")
    def report():
        data = body()
        source = data.get("source")
        if source not in ("ttgo", "mock"):
            raise APIError("source must be ttgo or mock.")
        impact = data.get("impact")
        unit = data.get("impact_unit")
        if impact is not None:
            impact = number(impact, "impact", 0, 1_000_000)
            if unit not in ("g", "m/s2"):
                raise APIError("An impact reading requires impact_unit of g or m/s2.")
        elif unit is not None:
            raise APIError("impact_unit requires an impact reading.")
        detected = None
        if "detected_at" in data:
            detected = captured_time(data["detected_at"], "detected_at")
        connection = db()
        # Serialize assignment + increment so simultaneous reports cannot create duplicates or lose counts.
        connection.execute("BEGIN IMMEDIATE")
        timestamp = now()
        if detected is not None and timestamp - detected > MAX_REPORT_AGE_SECONDS:
            raise APIError("Impact is more than 30 seconds old.", "impact_expired", 409)
        connection.execute("DELETE FROM phone_fixes WHERE captured_at<?", (timestamp - GPS_HISTORY_SECONDS,))
        try:
            position = report_position(connection, timestamp, detected, allow_last_saved=source == "ttgo")
        except APIError as error:
            if source != "ttgo" or error.code != "impact_location_unavailable":
                raise
            unlocated_id = connection.execute(
                "INSERT INTO unlocated_impacts (detected_at, created_at, impact, impact_unit) VALUES (?, ?, ?, ?)",
                (detected, timestamp, impact, unit)).lastrowid
            connection.commit()
            return jsonify(unlocated_impact_id=unlocated_id, area=None, location=None,
                           detected_at=iso(detected)), 201
        areas = active_areas(connection, timestamp)
        candidates = [(distance_m(position["lat"], position["lon"], row["lat"], row["lon"]), row)
                      for row in areas]
        candidates = [(distance, row) for distance, row in candidates if distance <= AREA_RADIUS_M + 1e-7]
        if candidates:
            _, area = min(candidates, key=lambda item: (
                round(item[0], 7), item[1]["created_at"].removesuffix("Z"), item[1]["id"]))
            area_id = area["id"]
        else:
            area_id = connection.execute("INSERT INTO areas (lat, lon, created_at) VALUES (?, ?, ?)",
                                         (position["lat"], position["lon"], timestamp)).lastrowid
        connection.execute("UPDATE areas SET incident_count=incident_count+1 WHERE id=?", (area_id,))
        incident_id = connection.execute(
            "INSERT INTO incidents (area_id, lat, lon, location_source, source, created_at, impact, impact_unit, "
            "detected_at, location_method) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (area_id, position["lat"], position["lon"], position["source"], source, timestamp, impact, unit,
             detected, position["method"])).lastrowid
        area = next(area for area in active_areas(connection, timestamp) if area["id"] == area_id)
        connection.commit()
        return jsonify(incident_id=incident_id, area=area, detected_at=iso(detected) if detected is not None else None,
                       location=position), 201

    @app.get("/api/hazards")
    def nearby():
        connection = db()
        connection.execute("BEGIN")
        timestamp = now()
        if "lat" in request.args or "lon" in request.args:
            try:
                lat, lon = coordinates({"lat": float(request.args["lat"]), "lon": float(request.args["lon"])})
            except (KeyError, ValueError):
                raise APIError("Provide both lat and lon as numbers.") from None
        else:
            position = effective_position(connection, timestamp)
            lat, lon = position["lat"], position["lon"]
        radius = None
        if "radius" in request.args:
            try:
                radius = number(float(request.args["radius"]), "radius", 0, 40_100_000)
            except ValueError:
                raise APIError("radius must be a number in metres.") from None
        areas = []
        for area in active_areas(connection, timestamp):
            distance = max(0, distance_m(lat, lon, area["lat"], area["lon"]) - AREA_RADIUS_M)
            if radius is None or distance <= radius:
                areas.append({**area, "distance_m": distance})
        connection.commit()
        return jsonify(areas=sorted(areas, key=lambda area: (area["distance_m"], area["id"])))

    @app.post("/api/demo/reset")
    def reset():
        body()  # Require JSON; normal cross-origin HTML forms cannot reset the demo.
        connection = db()
        with connection:
            connection.execute("DELETE FROM incidents")
            connection.execute("DELETE FROM unlocated_impacts")
            connection.execute("DELETE FROM areas")
        return jsonify(message="All demo areas and incidents cleared.")

    return app
