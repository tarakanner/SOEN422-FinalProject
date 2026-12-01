"""Event-time positioning, including existing-database compatibility."""
import math
from contextlib import closing
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from server import EARTH_RADIUS_M, create_app, db


class ImpactLocationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.clock = 1_800_000_000.0
        self.config = {"TESTING": True, "DATABASE": str(Path(self.temp.name) / "test.sqlite3"),
                       "CLOCK": lambda: self.clock}
        self.app = create_app(self.config)
        self.client = self.app.test_client()

    def stamp(self, timestamp):
        return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()

    def fix(self, timestamp, east_m=0, lon=None, source="phone"):
        lon = math.degrees(east_m / EARTH_RADIUS_M) if lon is None else lon
        response = self.client.post("/api/device/location", json={
            "lat": 0, "lon": lon, "accuracy_m": 8, "captured_at": self.stamp(timestamp), "source": source})
        self.assertEqual(response.status_code, 200, response.json)

    def report(self, detected):
        return self.client.post("/api/hazards", json={"source": "ttgo", "impact": .85,
                                                   "impact_unit": "g", "detected_at": self.stamp(detected)})

    def test_delayed_report_uses_interpolated_impact_position(self):
        start = self.clock
        self.fix(start)
        self.clock += 4
        self.fix(self.clock, east_m=100)
        self.clock += 6
        response = self.report(start + 2)
        self.assertEqual(response.status_code, 201, response.json)
        self.assertAlmostEqual(response.json["location"]["lon"], math.degrees(50 / EARTH_RADIUS_M))
        self.assertEqual(response.json["location"]["method"], "interpolated")
        self.assertEqual(response.json["location"]["fix_offset_seconds"], 2)
        with self.app.app_context():
            row = db().execute("SELECT * FROM incidents").fetchone()
            self.assertEqual((row["detected_at"], row["created_at"]), (start + 2, self.clock))
            self.assertEqual((row["source"], row["location_source"], row["location_method"]),
                             ("ttgo", "phone", "interpolated"))
            self.assertAlmostEqual(row["lon"], response.json["location"]["lon"])
            self.assertEqual(row["impact"], .85)

    def test_history_can_place_event_even_when_current_fix_is_stale(self):
        start = self.clock
        self.fix(start)
        self.clock += 20
        self.assertFalse(self.client.get("/api/state").json["device"]["can_report"])
        response = self.report(start)
        self.assertEqual(response.status_code, 201, response.json)
        self.assertEqual(response.json["location"]["method"], "exact")
        # Untimestamped reports retain the existing freshness requirement.
        self.assertEqual(self.client.post("/api/hazards", json={"source": "ttgo"}).status_code, 409)

    def test_area_assignment_uses_impact_position_instead_of_latest_fix(self):
        start = self.clock
        self.fix(start)
        original = self.report(start).json["area"]
        self.clock += 5
        self.fix(self.clock, east_m=100)
        self.clock += 1
        response = self.report(start)
        self.assertEqual(response.status_code, 201, response.json)
        self.assertEqual(response.json["area"]["id"], original["id"])
        self.assertEqual(response.json["area"]["incident_count"], 2)
        self.assertEqual(self.client.get("/api/state").json["totals"]["areas"], 1)

    def test_nearest_fix_on_either_side_and_five_second_boundary(self):
        start = self.clock
        self.fix(start)
        self.clock += 6
        response = self.report(start + 5)
        self.assertEqual(response.status_code, 201, response.json)
        self.assertEqual(response.json["location"]["method"], "nearest")
        self.assertEqual(response.json["location"]["fix_offset_seconds"], 5)
        self.assertEqual(self.report(start + 5.01).json["location"]["method"], "last_saved")
        # First GPS fix after the impact is usable if close enough.
        self.assertEqual(self.report(start - 3).json["location"]["fix_offset_seconds"], 3)

    def test_gps_gap_uses_last_saved_phone_fix_even_when_stale(self):
        self.fix(self.clock, east_m=100)
        self.clock += 61
        response = self.report(self.clock)
        self.assertEqual(response.status_code, 201, response.json)
        self.assertEqual(response.json["location"]["method"], "last_saved")
        self.assertEqual(response.json["location"]["fix_offset_seconds"], 61)
        self.assertAlmostEqual(response.json["area"]["lon"], math.degrees(100 / EARTH_RADIUS_M))
        with self.app.app_context():
            self.assertEqual(db().execute("SELECT location_method FROM incidents").fetchone()[0], "last_saved")

    def test_missing_gps_saves_impact_without_placing_it_on_map(self):
        start = self.clock
        self.clock += 20
        response = self.report(start + 10)
        self.assertEqual(response.status_code, 201, response.json)
        self.assertIsNone(response.json["area"])
        self.assertIsNone(response.json["location"])
        with self.app.app_context():
            saved = db().execute("SELECT * FROM unlocated_impacts").fetchone()
            self.assertEqual(saved["id"], response.json["unlocated_impact_id"])
            self.assertEqual((saved["detected_at"], saved["created_at"], saved["impact"], saved["impact_unit"]),
                             (start + 10, self.clock, .85, "g"))
        state = self.client.get("/api/state").json
        self.assertEqual(state["totals"]["incidents"], 1)
        self.assertEqual(state["totals"]["unlocated"], 1)
        self.assertEqual(state["areas"], [])
        self.clock += 7 * 24 * 60 * 60
        self.assertEqual(self.client.get("/api/state").json["totals"]["unlocated"], 0)

    def test_interpolation_crosses_date_line_on_short_arc(self):
        start = self.clock
        self.fix(start, lon=179.999)
        self.clock += 4
        self.fix(self.clock, lon=-179.999)
        response = self.report(start + 2)
        self.assertEqual(response.status_code, 201, response.json)
        self.assertAlmostEqual(abs(response.json["location"]["lon"]), 180)

    def test_old_and_bad_timestamps_do_not_increment_counts(self):
        self.fix(self.clock)
        for bad in (None, 123, True, "bad", "2026-11-27T12:00:00", self.stamp(self.clock + 3)):
            response = self.client.post("/api/hazards", json={"source": "ttgo", "detected_at": bad})
            self.assertEqual(response.status_code, 400, (bad, response.json))
        self.assertEqual(self.report(self.clock - 30.01).json["error"]["code"], "impact_expired")
        self.assertEqual(self.client.get("/api/state").json["totals"]["incidents"], 0)
        # Small future clock skew is clamped to receipt time, just like GPS fixes.
        self.assertEqual(self.report(self.clock + 1).status_code, 201)

    def test_thirty_second_age_boundary(self):
        start = self.clock
        self.fix(start)
        self.clock += 30
        self.assertEqual(self.report(start).status_code, 201)
        self.clock += .01
        self.assertEqual(self.report(start).status_code, 409)

    def test_manual_mode_keeps_selected_position(self):
        self.client.put("/api/device/mode", json={"mode": "manual", "lat": 45, "lon": -73})
        response = self.report(self.clock - 10)
        self.assertEqual(response.status_code, 201, response.json)
        self.assertEqual(response.json["location"], {"lat": 45, "lon": -73,
                                                   "source": "manual", "method": "manual"})

    def test_history_pruned_and_cleared_on_restart(self):
        start = self.clock
        self.fix(start)
        self.clock += 61
        self.fix(self.clock, east_m=100)
        with self.app.app_context():
            self.assertEqual(db().execute("SELECT count(*) FROM phone_fixes").fetchone()[0], 1)
        client = create_app(self.config).test_client()
        with self.app.app_context():
            self.assertEqual(db().execute("SELECT count(*) FROM phone_fixes").fetchone()[0], 0)
        self.assertEqual(client.post("/api/hazards", json={
            "source": "mock", "detected_at": self.stamp(self.clock)}).status_code, 409)

    def test_old_or_replayed_phone_fixes_do_not_enter_history(self):
        self.fix(self.clock)
        self.clock += 1
        response = self.client.post("/api/device/location", json={
            "lat": 0, "lon": 1, "accuracy_m": 8, "captured_at": self.stamp(self.clock - 1)})
        self.assertEqual(response.status_code, 409)
        with self.app.app_context():
            self.assertEqual(db().execute("SELECT count(*) FROM phone_fixes").fetchone()[0], 1)

    def test_existing_database_migration_preserves_incidents_and_is_repeatable(self):
        legacy = Path(self.temp.name) / "legacy.sqlite3"
        with closing(sqlite3.connect(legacy)) as connection:
            connection.executescript('''
                CREATE TABLE device (id INTEGER PRIMARY KEY, mode TEXT NOT NULL DEFAULT 'phone',
                    phone_lat REAL, phone_lon REAL, accuracy_m REAL, captured_at REAL,
                    manual_lat REAL, manual_lon REAL);
                INSERT INTO device (id) VALUES (1);
                CREATE TABLE phone_fixes (captured_at REAL PRIMARY KEY, lat REAL NOT NULL,
                    lon REAL NOT NULL, accuracy_m REAL NOT NULL);
                CREATE TABLE areas (id INTEGER PRIMARY KEY AUTOINCREMENT, lat REAL NOT NULL,
                    lon REAL NOT NULL, incident_count INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL);
                INSERT INTO areas VALUES (1, 0, 0, 1, 1800000000);
                CREATE TABLE incidents (id INTEGER PRIMARY KEY AUTOINCREMENT,
                    area_id INTEGER NOT NULL REFERENCES areas(id), lat REAL NOT NULL, lon REAL NOT NULL,
                    location_source TEXT NOT NULL, source TEXT NOT NULL, created_at REAL NOT NULL,
                    impact REAL, impact_unit TEXT);
                INSERT INTO incidents VALUES (1, 1, 0, 0, 'manual', 'ttgo', 1800000000, 1.2, 'g');
            ''')
        config = {**self.config, "DATABASE": str(legacy)}
        for _ in range(2):
            app = create_app(config)
            self.assertEqual(app.test_client().get("/api/state").json["totals"]["incidents"], 1)
            with app.app_context():
                row = db().execute("SELECT * FROM incidents").fetchone()
                self.assertEqual((row["id"], row["impact"], row["detected_at"], row["location_method"]),
                                 (1, 1.2, None, "arrival"))
                self.assertEqual(db().execute("SELECT phone_source FROM device").fetchone()[0], "phone")
                self.assertIn("source", [row["name"] for row in db().execute("PRAGMA table_info(phone_fixes)")])
        backup = Path(str(legacy) + ".before-impact-time.sqlite3")
        with closing(sqlite3.connect(backup)) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM incidents").fetchone()[0], 1)
            self.assertNotIn("detected_at", [row[1] for row in connection.execute("PRAGMA table_info(incidents)")])

    def test_mock_speed_and_travel_place_delayed_mock_and_ttgo_impacts(self):
        start = self.clock
        speed_kmh = 25
        for seconds in (0, 1, 2, 3, 4):
            self.clock = start + seconds
            self.assertEqual(self.client.post("/api/rider/speed", json={"speed_kmh": speed_kmh}).status_code, 200)
            self.fix(self.clock, east_m=speed_kmh / 3.6 * seconds, source="simulated")
        # After a three-second upload delay, use the 1.5s route position,
        # not the latest simulated position at 4s.
        self.clock = start + 4.5
        for source in ("mock", "ttgo"):
            response = self.client.post("/api/hazards", json={
                "source": source, "detected_at": self.stamp(start + 1.5)})
            self.assertEqual(response.status_code, 201, response.json)
            self.assertEqual(response.json["location"]["source"], "simulated")
            self.assertEqual(response.json["location"]["method"], "interpolated")
            self.assertAlmostEqual(response.json["location"]["lon"],
                                   math.degrees((speed_kmh / 3.6 * 1.5) / EARTH_RADIUS_M))
        with self.app.app_context():
            self.assertEqual([row[0] for row in db().execute("SELECT location_source FROM incidents")],
                             ["simulated", "simulated"])
        self.assertEqual(self.client.get("/api/state").json["device"]["position"]["source"], "simulated")

    def test_speed_alone_does_not_supply_a_location(self):
        self.client.post("/api/rider/speed", json={"speed_kmh": 25})
        self.assertIsNone(self.report(self.clock).json["location"])

    def test_switching_real_and_simulated_sources_clears_unrelated_history(self):
        self.fix(self.clock, east_m=1000)
        self.clock += 1
        self.fix(self.clock, source="simulated")
        with self.app.app_context():
            self.assertEqual([row[0] for row in db().execute("SELECT source FROM phone_fixes")], ["simulated"])
        self.clock += 1
        self.fix(self.clock, east_m=2000)
        self.assertEqual(self.report(self.clock).json["location"]["source"], "phone")
        with self.app.app_context():
            self.assertEqual([row[0] for row in db().execute("SELECT source FROM phone_fixes")], ["phone"])

    def test_invalid_location_source_is_rejected(self):
        self.assertEqual(self.client.post("/api/device/location", json={
            "lat": 0, "lon": 0, "accuracy_m": 0, "captured_at": self.stamp(self.clock),
            "source": "made-up"}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
