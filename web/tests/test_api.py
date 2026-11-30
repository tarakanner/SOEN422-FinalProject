import math
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from server import EARTH_RADIUS_M, ZONE_WEEK_SECONDS, create_app, db


class DemoTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.clock = 1_800_000_000.0
        self.config = {"TESTING": True, "DATABASE": str(Path(self.temp.name) / "test.sqlite3"),
                       "CLOCK": lambda: self.clock}
        self.app = create_app(self.config)
        self.client = self.app.test_client()

    def manual(self, east_m=0):
        lon = math.degrees(east_m / EARTH_RADIUS_M)
        response = self.client.put("/api/device/mode", json={"mode": "manual", "lat": 0, "lon": lon})
        self.assertEqual(response.status_code, 200)
        return response.json["device"]

    def phone(self, age=0, lat=45.5):
        stamp = datetime.fromtimestamp(self.clock - age, timezone.utc).isoformat()
        return self.client.post("/api/device/location", json={"lat": lat, "lon": -73.6,
                                                            "accuracy_m": 30, "captured_at": stamp})

    def report(self, source="mock", **extra):
        response = self.client.post("/api/hazards", json={"source": source, **extra})
        self.assertEqual(response.status_code, 201, response.json)
        return response.json["area"]

    def state(self):
        return self.client.get("/api/state").json

    def test_colour_transitions_and_server_attached_position(self):
        self.manual()
        for count in range(1, 11):
            area = self.report("ttgo" if count % 2 else "mock", lat=80, lon=90, incident_count=100)
            self.assertEqual(area["incident_count"], count)
            self.assertEqual(area["status"], "yellow" if count < 6 else "red")
            self.assertEqual((area["lat"], area["lon"]), (0, 0))
        self.assertEqual(self.state()["totals"], {"areas": 1, "incidents": 10, "yellow": 0, "red": 1})

    def test_inactive_zones_age_without_new_reports(self):
        self.manual()
        for _ in range(6):
            red = self.report()
        self.manual(100)
        yellow = self.report()

        self.clock += ZONE_WEEK_SECONDS - 1
        self.assertEqual([area["status"] for area in self.state()["areas"]], ["red", "yellow"])
        self.clock += 1
        areas = self.state()["areas"]
        self.assertEqual([(area["id"], area["status"], area["incident_count"]) for area in areas],
                         [(red["id"], "yellow", 0)])
        self.assertEqual(len(self.client.get("/api/hazards").json["areas"]), 1)
        self.manual()
        self.assertIsNone(self.client.post("/api/rider/speed", json={"speed_kmh": 12}).json["zone"])
        self.clock += ZONE_WEEK_SECONDS
        self.assertEqual(self.state()["areas"], [])
        self.manual(100)
        self.assertNotEqual(self.report()["id"], yellow["id"])

    def test_reports_outside_the_rolling_week_stop_counting(self):
        self.manual()
        for _ in range(5):
            self.report()
        self.clock += 1
        self.assertEqual(self.report()["status"], "red")
        self.clock += ZONE_WEEK_SECONDS - 1
        area, = self.state()["areas"]
        self.assertEqual((area["incident_count"], area["status"]), (1, "yellow"))

    def test_25_m_inclusive_boundary_and_fixed_centres(self):
        self.manual()
        first = self.report()
        self.manual(25)
        self.assertEqual(self.report()["id"], first["id"])
        self.manual(25.01)
        second = self.report()
        self.assertNotEqual(second["id"], first["id"])
        self.assertEqual(self.state()["areas"][0]["lon"], 0)

    def test_nearest_area_and_oldest_tie(self):
        self.manual()
        first = self.report()
        self.manual(40)
        second = self.report()
        self.manual(22)
        self.assertEqual(self.report()["id"], second["id"])
        self.manual(20)
        self.assertEqual(self.report()["id"], first["id"])
        self.assertEqual(self.state()["totals"]["incidents"], 4)

    def test_stale_at_15_seconds_and_no_replay(self):
        self.assertEqual(self.phone().status_code, 200)
        self.report("ttgo")
        self.clock += 14.99
        self.assertTrue(self.state()["device"]["can_report"])
        self.clock += 0.01
        self.assertFalse(self.state()["device"]["can_report"])
        response = self.client.post("/api/hazards", json={"source": "ttgo"})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.state()["totals"]["incidents"], 1)
        self.assertEqual(self.phone(age=15).status_code, 409)  # Re-upload cannot freshen old fix.
        self.phone()
        self.report()
        self.assertEqual(self.state()["totals"]["incidents"], 2)

    def test_manual_override_survives_phone_updates_and_staleness(self):
        self.phone()
        self.manual(100)
        self.clock += 30
        self.phone()
        device = self.state()["device"]
        self.assertEqual(device["mode"], "manual")
        self.assertEqual(device["position"]["lat"], 0)
        self.report()
        self.client.put("/api/device/mode", json={"mode": "phone"})
        self.assertEqual(self.report()["lat"], 45.5)
        self.clock += 15
        self.manual()
        self.assertTrue(self.state()["device"]["can_report"])
        self.client.put("/api/device/mode", json={"mode": "phone"})
        self.assertFalse(self.state()["device"]["can_report"])

    def test_no_position_is_not_an_implicit_montreal_report(self):
        self.assertIsNone(self.state()["device"]["position"])
        self.assertEqual(self.client.post("/api/hazards", json={"source": "mock"}).status_code, 409)
        self.assertEqual(self.client.get("/api/hazards").status_code, 409)

    def test_out_of_order_and_future_phone_fixes(self):
        self.phone()
        self.clock += 1
        self.assertEqual(self.phone(age=2).status_code, 409)
        self.assertEqual(self.phone(age=-30).status_code, 400)
        self.assertEqual(self.phone().status_code, 200)

    def test_reset_clears_history_and_keeps_shared_location(self):
        self.manual(100)
        self.report()
        position = self.state()["device"]
        self.assertEqual(self.client.post("/api/demo/reset", json={}).status_code, 200)
        self.assertEqual(self.state()["device"], position)
        self.assertEqual(self.state()["totals"]["incidents"], 0)
        with self.app.app_context():
            self.assertEqual(db().execute("SELECT count(*) FROM incidents").fetchone()[0], 0)
        self.assertEqual(self.report()["incident_count"], 1)

    def test_restart_retains_reports_but_requires_new_location(self):
        self.manual()
        self.report()
        other = create_app(self.config).test_client()
        state = other.get("/api/state").json
        self.assertEqual(state["totals"]["incidents"], 1)
        self.assertEqual(state["device"]["mode"], "phone")
        self.assertFalse(state["device"]["can_report"])

    def test_two_clients_share_state(self):
        other = self.app.test_client()
        self.manual()
        self.report()
        self.assertEqual(other.get("/api/state").json, self.state())

    def test_concurrent_incidents_do_not_lose_counts_or_duplicate_areas(self):
        self.manual()
        def post_one(_):
            with self.app.test_client() as client:
                return client.post("/api/hazards", json={"source": "ttgo"}).status_code
        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(list(pool.map(post_one, range(24))), [201] * 24)
        state = self.state()
        self.assertEqual(state["totals"]["areas"], 1)
        self.assertEqual(state["totals"]["incidents"], 24)

    def test_nearby_distance_is_to_area_boundary(self):
        self.manual()
        self.report()
        self.manual(40)
        self.report()
        self.manual(10)
        areas = self.client.get("/api/hazards?radius=0").json["areas"]
        self.assertEqual(len(areas), 1)
        self.assertEqual(areas[0]["distance_m"], 0)
        areas = self.client.get("/api/hazards?lat=0&lon=0&radius=15.01").json["areas"]
        self.assertEqual(len(areas), 2)
        self.assertAlmostEqual(areas[1]["distance_m"], 15)

    def test_invalid_inputs_do_not_create_incidents(self):
        self.manual()
        for payload in ({"mode": "manual", "lat": True, "lon": 0},
                        {"mode": "manual", "lat": 91, "lon": 0},
                        {"mode": "manual", "lat": 0, "lon": float("nan")},
                        {"mode": "other"}):
            self.assertEqual(self.client.put("/api/device/mode", json=payload).status_code, 400)
        for payload in ({}, {"source": "unknown"}, {"source": "ttgo", "impact": 2},
                        {"source": "mock", "impact": -1, "impact_unit": "g"}):
            self.assertEqual(self.client.post("/api/hazards", json=payload).status_code, 400)
        self.assertEqual(self.client.get("/api/hazards?lat=0").status_code, 400)
        self.assertEqual(self.client.get("/api/hazards?radius=nan").status_code, 400)
        self.assertEqual(self.client.post("/api/demo/reset", data="").status_code, 415)
        self.assertEqual(self.state()["totals"]["incidents"], 0)

    def test_impact_units_and_source_are_preserved(self):
        self.manual()
        self.report("ttgo", impact=2.5, impact_unit="g")
        with self.app.app_context():
            row = db().execute("SELECT * FROM incidents").fetchone()
            self.assertEqual((row["source"], row["location_source"], row["impact"], row["impact_unit"]),
                             ("ttgo", "manual", 2.5, "g"))

    def test_rider_speed_is_shared_and_goes_stale(self):
        self.assertEqual(self.state()["rider"]["speed_kmh"], None)
        self.assertFalse(self.state()["rider"]["fresh"])
        response = self.client.post("/api/rider/speed", json={"speed_kmh": 18.5})
        self.assertEqual(response.status_code, 200, response.json)
        rider = self.state()["rider"]
        self.assertEqual((rider["speed_kmh"], rider["fresh"], rider["age_seconds"]), (18.5, True, 0))
        self.clock += 5
        self.assertFalse(self.state()["rider"]["fresh"])
        for bad in ({"speed_kmh": -1}, {"speed_kmh": 101}, {"speed_kmh": "fast"}, {"speed_kmh": True}, {}):
            response = self.client.post("/api/rider/speed", json=bad)
            self.assertEqual(response.status_code, 400, bad)
        self.assertEqual(self.state()["rider"]["speed_kmh"], 18.5)
        self.assertEqual(self.state()["totals"]["incidents"], 0)

    def test_speed_reply_reports_yellow_and_red_brake_zones(self):
        def zone(east_m=0):
            self.manual(east_m)
            response = self.client.post("/api/rider/speed", json={"speed_kmh": 12})
            self.assertEqual(response.status_code, 200, response.json)
            return response.json["zone"]

        self.assertIsNone(zone())  # No areas yet.
        self.manual()
        for _ in range(2):
            self.report()
        self.assertIsNone(zone())  # Fewer than three recent reports do not trigger braking.
        self.report()
        self.assertEqual(zone(), {"area_id": 1, "status": "yellow"})
        self.assertEqual(zone(25)["status"], "yellow")  # Inclusive 25 m boundary.
        self.assertIsNone(zone(25.01))
        self.manual(20)
        for _ in range(10):
            self.report()  # Joins area 1 (now red).
        self.assertEqual(zone(10), {"area_id": 1, "status": "red"})
        self.assertIsNone(zone(30))
        self.client.put("/api/device/mode", json={"mode": "phone"})
        self.assertIsNone(self.client.post("/api/rider/speed", json={"speed_kmh": 12}).json["zone"])

    def test_page_assets_and_json_errors(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        for asset in ("app.js", "style.css"):
            with self.client.get(f"/static/{asset}") as response:
                self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get("/api/missing").json["error"]["code"], "not_found")
        self.assertEqual(self.client.get("/api/state").headers["Cache-Control"], "no-store")


if __name__ == "__main__":
    unittest.main()
