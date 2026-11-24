"""Small shared-device demo API. All distances are in metres."""

import math
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, current_app, g, jsonify, render_template, request
from werkzeug.exceptions import HTTPException

AREA_RADIUS_M = 25
STALE_SECONDS = 15
RIDER_STALE_SECONDS = 5
MAX_SPEED_KMH = 100
EARTH_RADIUS_M = 6_371_000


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


def captured_time(value):
    if not isinstance(value, str):
        raise APIError("captured_at must be an ISO 8601 timestamp with a timezone.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError()
        timestamp = parsed.timestamp()
    except (ValueError, OverflowError):
        raise APIError("captured_at must be an ISO 8601 timestamp with a timezone.") from None
    if timestamp < 0 or timestamp > now() + 2:
        raise APIError("captured_at is invalid or more than 2 seconds in the future.")
    # Tolerate small phone/server clock skew without extending freshness.
    return min(timestamp, now())


def device_state(row, timestamp):
    age = None if row["captured_at"] is None else max(0, timestamp - row["captured_at"])
    phone_status = "unavailable" if age is None else ("stale" if age >= STALE_SECONDS else "fresh")
    phone = None if age is None else {
        "lat": row["phone_lat"], "lon": row["phone_lon"],
        "accuracy_m": row["accuracy_m"], "captured_at": iso(row["captured_at"]),
        "age_seconds": age,
    }
    if row["mode"] == "manual":
        position = {"lat": row["manual_lat"], "lon": row["manual_lon"], "source": "manual"}
        status = "manual"
    else:
        position = None if phone is None else {**phone, "source": "phone"}
        status = phone_status
    return {"id": "demo-1", "mode": row["mode"], "status": status,
            "position": position, "phone": phone, "phone_status": phone_status,
            "can_report": status in ("fresh", "manual"), "stale_after_seconds": STALE_SECONDS}


def rider_state(row, timestamp):
    age = None if row["updated_at"] is None else max(0, timestamp - row["updated_at"])
    return {"speed_kmh": row["speed_kmh"], "updated_at": None if age is None else iso(row["updated_at"]),
            "age_seconds": age, "fresh": age is not None and age < RIDER_STALE_SECONDS,
            "stale_after_seconds": RIDER_STALE_SECONDS}


BRAKE_ZONE_STATUSES = ("red", "orange")


def brake_zone(connection, timestamp):
    """The worst orange/red area containing the shared device position, or None (also when no position)."""
    device = device_state(connection.execute("SELECT * FROM device WHERE id=1").fetchone(), timestamp)
    if not device["can_report"]:
        return None
    position = device["position"]
    zones = []
    for row in connection.execute("SELECT * FROM areas ORDER BY id"):
        area = area_data(row)
        distance = distance_m(position["lat"], position["lon"], row["lat"], row["lon"])
        if area["status"] in BRAKE_ZONE_STATUSES and distance <= AREA_RADIUS_M + 1e-7:
            zones.append((BRAKE_ZONE_STATUSES.index(area["status"]), distance, area))
    if not zones:
        return None
    area = min(zones, key=lambda zone: zone[:2])[2]
    return {"area_id": area["id"], "status": area["status"]}


def effective_position(connection, timestamp):
    state = device_state(connection.execute("SELECT * FROM device WHERE id = 1").fetchone(), timestamp)
    if not state["can_report"]:
        raise APIError("Phone location is stale or unavailable. Refresh it or select a test location.",
                       "location_unavailable", 409)
    return state["position"]


def area_data(row):
    count = row["incident_count"]
    return {"id": row["id"], "lat": row["lat"], "lon": row["lon"],
            "radius_m": AREA_RADIUS_M, "incident_count": count,
            "status": "red" if count >= 10 else "orange" if count >= 3 else "yellow",
            "created_at": iso(row["created_at"])}


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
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
        connection.executescript(Path(__file__).with_name("schema.sql").read_text())
        # A new server session requires a new phone fix or explicit test selection.
        connection.execute("UPDATE device SET mode='phone', phone_lat=NULL, phone_lon=NULL, "
                           "accuracy_m=NULL, captured_at=NULL, manual_lat=NULL, manual_lon=NULL WHERE id=1")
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
        return render_template("index.html")

    @app.get("/api/state")
    def state():
        connection = db()
        # Read device, counts and areas from one consistent snapshot.
        connection.execute("BEGIN")
        timestamp = now()
        device = device_state(connection.execute("SELECT * FROM device WHERE id=1").fetchone(), timestamp)
        rider = rider_state(connection.execute("SELECT * FROM rider WHERE id=1").fetchone(), timestamp)
        areas = [area_data(row) for row in connection.execute("SELECT * FROM areas ORDER BY id")]
        totals = {colour: sum(a["status"] == colour for a in areas) for colour in ("yellow", "orange", "red")}
        connection.commit()
        return jsonify(server_time=iso(timestamp), device=device, rider=rider, areas=areas,
                       totals={"areas": len(areas), "incidents": sum(a["incident_count"] for a in areas), **totals})

    @app.post("/api/device/location")
    def location():
        data = body()
        lat, lon = coordinates(data)
        accuracy = number(data.get("accuracy_m"), "accuracy_m", 0, 40_100_000)
        captured = captured_time(data.get("captured_at"))
        connection = db()
        connection.execute("BEGIN IMMEDIATE")
        old = connection.execute("SELECT captured_at FROM device WHERE id=1").fetchone()[0]
        if old is not None and captured <= old:
            raise APIError("This phone fix is not newer than the stored fix.", "old_location", 409)
        connection.execute("UPDATE device SET phone_lat=?, phone_lon=?, accuracy_m=?, captured_at=? WHERE id=1",
                           (lat, lon, accuracy, captured))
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
        connection = db()
        # Serialize assignment + increment so simultaneous reports cannot create duplicates or lose counts.
        connection.execute("BEGIN IMMEDIATE")
        timestamp = now()
        position = effective_position(connection, timestamp)
        candidates = [(distance_m(position["lat"], position["lon"], row["lat"], row["lon"]), row)
                      for row in connection.execute("SELECT * FROM areas ORDER BY created_at, id")]
        candidates = [(distance, row) for distance, row in candidates if distance <= AREA_RADIUS_M + 1e-7]
        if candidates:
            _, area = min(candidates, key=lambda item: (round(item[0], 7), item[1]["created_at"], item[1]["id"]))
            area_id = area["id"]
        else:
            area_id = connection.execute("INSERT INTO areas (lat, lon, created_at) VALUES (?, ?, ?)",
                                         (position["lat"], position["lon"], timestamp)).lastrowid
        connection.execute("UPDATE areas SET incident_count=incident_count+1 WHERE id=?", (area_id,))
        incident_id = connection.execute(
            "INSERT INTO incidents (area_id, lat, lon, location_source, source, created_at, impact, impact_unit) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (area_id, position["lat"], position["lon"], position["source"], source, timestamp, impact, unit)).lastrowid
        area = area_data(connection.execute("SELECT * FROM areas WHERE id=?", (area_id,)).fetchone())
        connection.commit()
        return jsonify(incident_id=incident_id, area=area), 201

    @app.get("/api/hazards")
    def nearby():
        connection = db()
        connection.execute("BEGIN")
        if "lat" in request.args or "lon" in request.args:
            try:
                lat, lon = coordinates({"lat": float(request.args["lat"]), "lon": float(request.args["lon"])})
            except (KeyError, ValueError):
                raise APIError("Provide both lat and lon as numbers.") from None
        else:
            position = effective_position(connection, now())
            lat, lon = position["lat"], position["lon"]
        radius = None
        if "radius" in request.args:
            try:
                radius = number(float(request.args["radius"]), "radius", 0, 40_100_000)
            except ValueError:
                raise APIError("radius must be a number in metres.") from None
        areas = []
        for row in connection.execute("SELECT * FROM areas ORDER BY id"):
            area = area_data(row)
            distance = max(0, distance_m(lat, lon, row["lat"], row["lon"]) - AREA_RADIUS_M)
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
            connection.execute("DELETE FROM areas")
        return jsonify(message="All demo areas and incidents cleared.")

    return app
