# SOEN 422 — Roadwatch

## WEBSITE: https://roadwatchproject.pythonanywhere.com

Urban micromobility prototype: report road impacts, group them into pothole areas,
and display them on a shared map. The Flask website/API is deployed at
[roadwatchproject.pythonanywhere.com](https://roadwatchproject.pythonanywhere.com/).
Reporter impact uploads have passed a bench test; see the [Reporter firmware guide](firmware/collision-detection/README.md).
See [deployment and update steps](docs/Deployment.md).

```text
web/
  server/           # Flask API, schema, templates, CSS and JavaScript
  tests/
  requirements.txt
firmware/           # Embedded nodes
Models/             # Hardware models
Makefile            # Run setup, dev and test from the repository root
```

## Run locally

Python 3.10+ and Make are required. From the repository root:

```sh
make setup     # Create .venv and install Flask (first run)
make dev       # Start website and API; Ctrl+C stops them
```

Open `http://localhost:5050`. The command also prints local-network URLs for a
phone on the same Wi-Fi. If port 5050 is occupied,
use `make dev PORT=5051`. Port 5000 is often used by macOS AirPlay. Allow incoming connections through your firewall for
phone testing. Some Wi-Fi/hotspot networks isolate devices from each other.

Flask serves both frontend and backend; no Node build step is required. SQLite
data lives in ignored `web/instance/hazards.sqlite3`. Set `DATABASE_PATH` to override
the path (relative paths resolve from `web/`; absolute paths work as well).
Counts survive restarts; a new server session requires a new phone fix
or a new manual test location. Run only one application instance for this demo.

## Run the Reporter

Turn on the hotspot configured in the local, ignored
`firmware/collision-detection/secrets.h`, connect the TTGO over USB, then run:

```sh
make ttgo       # Compile, upload, and open Serial; firmware joins the hotspot
```

With multiple USB boards, add `SERIAL_PORT=/dev/cu.usbserial-57450005571`.
Use `make ttgo-monitor` to view a board that is already programmed, and
`make ttgo-setup` on a new machine. See the [firmware guide](firmware/collision-detection/README.md)
for credentials, dependencies and calibration. Ctrl-C closes the monitor; the
board continues detecting and uploading.

## Try the demo

1. Open **Location settings**, then choose **Pick test location on map**, tap a point, then **Apply test location**.
   Alternatively, enter latitude/longitude (for example `45.4973`, `-73.5789`).
2. Press **Mock collision**. Each accepted press adds one incident to the nearest
   active area within 25 m, or starts a new area. Centres stay fixed. Yellow marks
   1–5 reports in the last seven days and red marks 6 or more. After seven days
   without a report, a zone that was red at its last report stays visible in
   yellow for one more week. Other zones disappear after the first week.
   Overlap counts once. Distance ties use the oldest area, then its ID.
3. Open the same server on another screen. Both read the same device position,
   areas, and counts every 2 seconds. The initial map view is Montreal; it is not
   an assumed device location.
4. **Reset all demo data** asks for confirmation, then removes all areas and
   incident history. The current device location/mode stays unchanged.

**Phone location:** on the designated phone, press **Use this phone’s location**
and grant browser permission. The page requests a fresh fix every 5 seconds
(without overlapping requests). Keep the page open. The laptop simply displays
that phone's position; do not start location sharing on the laptop. **Use phone
location** switches the shared mode back to the existing phone source without
requesting this browser's location. **Stop sharing** stops this browser's updates.

Geolocation requires HTTPS or a trusted localhost context. A phone opening an
ordinary `http://192.168…` URL can use manual tests, but cannot share real location.
Actual phone geolocation testing needs trusted local HTTPS or the hosted HTTPS
site above. This repository does not install certificates or create a tunnel.

Fixes expire 15 seconds after capture. Stale position remains visible, but
untimestamped phone-mode incidents are rejected. Timestamped TTGO impacts can
use recent GPS history as described below. Accuracy worse than 25 m is shown as a warning,
not blocked. Manual test mode overrides phone updates globally and does not expire.
Denied permission, unavailable GPS, and network failures are shown in the UI.
Background/locked-screen tracking is not guaranteed. Maps/Leaflet/fonts use internet
resources; coordinate entry and the API still work if the map cannot load.

## Test mock travel and impact placement

1. Use **Ride simulation** beside the map: draw a route, choose a fixed speed,
   then press **Start ride**.
   For live mock speed, choose **From rider device (live)** and run
   `python3 scripts/mock_rider_speed.py` (add
   `--url https://roadwatchproject.pythonanywhere.com` for the hosted demo).
2. The browser moves along the route using speed and elapsed time. It publishes
   a timestamped location every second with `source: "simulated"`. Stop real
   phone location sharing on other screens while using the simulator.
3. Press **Mock collision** or jolt the connected Reporter. Mock clicks and
   updated Reporter uploads carry the detection timestamp, so delayed reports
   use the earlier route position. Simulated locations remain labelled in the
   shared view and stored incidents; they are not real GPS readings.
4. Stopping/finishing a ride stops position updates. The last simulated fix
   becomes stale after 15 seconds, but recent timestamped impacts can still
   match history for up to 30 seconds. Applying a fixed manual location retains
   the original static test behavior.

The speed script alone sends speed, without coordinates. A running browser route
is required for mock travel. Route movement does not create incidents by itself.
Changing between phone GPS and simulated travel clears the previous source's
history, so the two journeys are never interpolated together. Area circles keep
fixed centres and a 25 m radius; they do not mark every individual impact point.

## Rider bike link (Bluetooth)

The rider board (`firmware/rider-nano`) has no Wi-Fi. It advertises over Bluetooth Low Energy as
**Roadwatch Rider**. On the rider's phone, open the site and press **Connect bike**. The page then
receives the wheel speed once a second and posts it to `/api/rider/speed`. It also writes the zone
from the reply (none/yellow/red) back to the board. The server sends a brake zone
only when it has at least three reports in the last seven days. The board brakes
above 10 km/h when it receives a brake zone.
If the page closes or the server is unreachable, the board forgets the zone after 5 s and releases
the brake. Web Bluetooth needs Chrome or Edge on Android or desktop over HTTPS. iPhone Safari does
not support it (the Bluefy browser does). The firmware needs the `NimBLE-Arduino` 2.x and `LoRa`
libraries.

The rider board is also the hub for the Reporter TTGO (`firmware/collision-detection`), which has
no Wi-Fi either. The Reporter sends impacts over LoRa, the rider board acknowledges them and holds
them, and the connected page posts them to `/api/hazards`. Only the phone talks to the server.

## API

JSON requests/responses; decimal-degree `lat`/`lon`, metres for distances, UTC ISO
8601 timestamps. One shared device (`demo-1`), no user accounts. The server decides
which location, area, count, and colour apply.

| Method and route | Purpose / request |
| --- | --- |
| `GET /api/state` | Device mode, effective location/status, rider speed, all areas and totals |
| `POST /api/device/location` | Phone fix: `lat`, `lon`, `accuracy_m`, `captured_at`; optional `source` is `phone` (default) or `simulated` |
| `PUT /api/device/mode` | `{"mode":"phone"}` or `{"mode":"manual","lat":45.4973,"lon":-73.5789}` |
| `POST /api/hazards` | `{"source":"mock"}` or `{"source":"ttgo","detected_at":"2026-11-27T21:00:00.123Z"}`; server attaches location |
| `GET /api/hazards` | Nearby areas relative to shared device position; optional `radius` in metres |
| `GET /api/hazards?lat=45.5&lon=-73.6&radius=100` | Query relative to explicit coordinates |
| `POST /api/rider/speed` | Rider wheel speed (relayed by the page over Bluetooth): `{"speed_kmh":18.5}` (0–100); stale after 5 s. Reply includes the brake `zone` |
| `POST /api/demo/reset` | JSON `{}` clears all areas/incidents |

Areas contain `id`, `lat`, `lon`, `radius_m`, `incident_count`, `status`, and
`created_at`. Nearby queries add `distance_m` to the circle's boundary (zero
inside). `radius` filters by that boundary distance; omitted radius returns all
areas sorted by distance. There is no automatic expiry of areas/incidents.

Optional impact data requires both `impact` (nonnegative magnitude) and
`impact_unit` (`g` or `m/s2`); exact sensor interpretation belongs to firmware work.
Incidents record server acceptance time and preserve mock/TTGO and phone/manual
source separately. TTGO and mock uploads may include `detected_at`, an ISO 8601 impact
timestamp with a timezone. In phone mode, the server uses fixes captured around
that time rather than the location when the report arrives. It interpolates
between bracketing fixes when each is within 5 seconds, otherwise uses the
nearest fix within 5 seconds. No speed-based extrapolation is performed. The
server prunes GPS history older than 60 seconds on fix/report requests and clears
it on restart. Timestamped events older than 30 seconds return HTTP 409.
Timestamped reports can use valid historical fixes even if the latest phone
position has since gone stale. Without usable history, they return HTTP 409;
they never fall back to arrival-time phone coordinates. Manual mode continues
to use the currently selected test location. Older mock and TTGO uploads without
`detected_at` retain arrival-time behavior and the 15-second freshness limit.

The report response adds `detected_at` and `location`: the actual incident
coordinates/source plus `method` (`exact`, `interpolated`, `nearest`, `manual`,
or legacy `arrival`). Phone/simulated-history matches include `fix_offset_seconds` (largest
source-fix time offset for interpolation) and `accuracy_m` (largest source GPS
accuracy radius, not a bound on interpolation error). Areas keep their fixed
centres, so `location` can differ from `area` coordinates. Stored incidents retain
the event timestamp and matching method. GPS noise, turns between fixes, and
clock errors still limit the estimate; both devices must share the same journey.

Stale/unavailable location returns HTTP 409 without counting.
Invalid inputs return 400; JSON is required for writes. Phone fixes must be newer
than the stored fix; timestamps more than 2 seconds in the future are rejected.
Duplicate uploads of an old fix cannot refresh its age. Phone/server clocks should
be synchronized for testing. Incidents are not queued or automatically retried:
after an uncertain network result, check counts before sending again.

## Verification and scope

```sh
make test
node --test web/tests/test_ride_simulation.cjs  # Route-controller tests (Node.js)
```

Tests cover area thresholds/boundaries/overlap, shared state, server-side location,
stale rejection, impact-time GPS matching, database upgrades, input validation,
concurrent reports, reset, and restart persistence. Real phone GPS matching during
motion and Nano warnings/braking need hardware testing. This is a bench prototype, not a validated riding-safety system.

Deployment is tracked in [#24](https://github.com/tarakanner/SOEN422-FinalProject/issues/24),
using PythonAnywhere Free with its WSGI hosting and persistent SQLite outside the
source checkout. The GitHub Actions workflow tests and deploys `web/` changes
on `main` once the `PYTHONANYWHERE_API_TOKEN` repository secret is configured. See [Deployment.md](docs/Deployment.md) for the
configuration, verification, rollback, and monthly renewal steps.
The application source is under `web/`, with dependencies in `web/requirements.txt`.
The hosted demo has no accounts/access control; location/state and reset are shared
publicly. Use test coordinates until access control is added. Phone-supplied positioning is a change
from the proposal's mock GPS and should be documented for teaching-team approval.

## References

- [Flask](https://flask.palletsprojects.com/) — Python web framework.
- [Leaflet 1.9.4](https://github.com/Leaflet/Leaflet/tree/v1.9.4) — BSD-2-Clause map library, loaded from unpkg.
- [OpenStreetMap](https://www.openstreetmap.org/copyright) — map data and tile attribution.
- [Browser Geolocation API](https://www.w3.org/TR/geolocation/) — permission-based phone positioning.
