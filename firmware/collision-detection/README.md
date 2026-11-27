# Reporter impact detection

TTGO ESP32 LoRa V1.3 (PCB 20190614), with GY-511 compatible with the
LSM303DLHC accelerometer. Keep the existing wiring:

| GY-511 | TTGO | Wire |
| --- | --- | --- |
| VIN | 3.3V | Red |
| GND | GND | Black |
| SDA | GPIO17 | Green |
| SCL | GPIO16 | Blue |

The LoRa V1.3 OLED uses GPIO21/22, without a GPIO reset connection. This
sensor bus can use GPIO17/16 independently. No display library is used.
See [LilyGO's V1.3 definitions](https://github.com/Xinyuan-LilyGO/LilyGo-LoRa-Series/blob/master/examples/OLED/SSD1306UiDemo/utilities.h#L143-L181).
Expected 7-bit I2C addresses: accel 0x19, magnetometer 0x1E; only acceleration
is initialized/read. Runtime sampling checks I2C transfer results directly.
[LSM303DLHC datasheet](https://www.st.com/resource/en/datasheet/lsm303dlhc.pdf).

## Run from the repository root

For a complete run, turn on your configured hotspot and connect the TTGO over USB:

```sh
make ttgo
```

This compiles, uploads, and opens the serial monitor. The Reporter joins the
hotspot automatically using ignored `secrets.h`; there is no password on the
command line. The firmware keeps running after Ctrl-C closes the monitor and
also reconnects on power-up without a Mac command.

If more than one USB serial device is connected, specify the TTGO:

```sh
make ttgo SERIAL_PORT=/dev/cu.usbserial-57450005571
```

Other targets: `make ttgo-setup` installs dependencies, `make ttgo-upload`
compiles/uploads, and `make ttgo-monitor` opens Serial without reflashing.
A single macOS USB serial port is detected automatically; otherwise specify
`SERIAL_PORT` (or `REPORTER_PORT` for the shell script). Close other serial
monitors before uploading.

The equivalent explicit CLI helper commands are:

```sh
bash scripts/reporter.sh ports
bash scripts/reporter.sh compile
bash scripts/reporter.sh upload /dev/cu.usbserial-57450005571
bash scripts/reporter.sh monitor /dev/cu.usbserial-57450005571
```

`upload` compiles first and uses 115200 baud (921600 failed on this USB
connection). Close the monitor with Ctrl-C before another upload. Press RESET
with the monitor open to see the startup scan again. If an upload stays at
Connecting, hold BOOT, tap RESET, and release BOOT when writing begins.
Only the explicitly supplied port is used; recheck it after reconnecting USB.

The script uses `arduino-cli` on PATH, or the CLI bundled in macOS Arduino IDE.
Set `ARDUINO_CLI` to override. CLI 1.5.1 and ESP32 core 3.3.12 were already
installed on the test Mac. Libraries and build output stay in ignored `.arduino/`.
On another Mac, install Arduino IDE (or `brew install arduino-cli`), then:

```sh
bash scripts/reporter.sh setup
```

Setup installs ESP32 core 3.3.12, Adafruit LSM303 Accel 1.1.9,
Adafruit Unified Sensor 1.1.15, and Adafruit BusIO 1.17.4.
Board target is `esp32:esp32:esp32`, with explicit sensor GPIOs.
The connected USB adapter already worked; no driver installation was needed.

## Detection and calibration

1. Leave the board still after reset. After 200 stable fresh samples (~2 s),
   `READY baseline=...` appears. Moving during calibration restarts the window.
2. `ACCEL` prints XYZ, total magnitude, and the maximum deviation observed
   since the previous log, five times a second. Samples are taken at about
   100 Hz with a +/-8g measurement range; short peaks can still be missed.
3. Tap/jolt the breadboard gently. `COLLISION` prints the timestamp, total
   magnitude, and absolute difference from the stationary baseline in g.
4. Check at least 30 seconds stationary and several separated taps. Each
   accepted event is at least one second after the previous event. Acceleration
   must return near baseline before another impact is eligible.
5. Send `r` to collect a new baseline. Edit `IMPACT_THRESHOLD_G` near the top
   of the sketch and re-upload to tune it. The starting threshold is 0.75g;
   it is not a validated road/pothole threshold.

Baseline subtraction accounts for the observed stationary offset (~1.11g);
it does not calibrate axis scale/offset. Changing orientation can change this
bias; recalibrate in the final mounting orientation. Magnitude-based detection
can respond to jolts in any direction and does not classify potholes. Slow
orientation changes are usually smaller than the impact threshold.

I2C read failures suspend detection and restart calibration. An initialization
failure requires checking wiring and resetting. Sampling/calibration/cooldown
use `millis()` without deliberate delays; I2C and serial transfers take finite
time. Cloud reporting runs on a separate task; no GPS, wheel speed, or braking logic is included.

## Bench evidence

The initial sensor test compiled/uploaded successfully. Flat: X~-0.026g,
Y~0.035g, Z~-1.110g. Tilted: Y~0.878g, Z~-0.602g. Orientation response
confirmed. Impact-firmware hardware checks are recorded after testing below.

Impact firmware bench test (2026-11-27): calibration baseline 1.122g.
Six accepted events were observed during the two tap/jolt attempts; all event
gaps were at least 1180 ms. Gentle taps around 0.23-0.27g did not trigger the
0.75g threshold. A final quiet capture of at least 39.6 seconds had maximum
sampled deviation 0.024g, zero collision events, and zero I2C errors.
This is a limited bench check; mounting and road-vibration calibration remain.


## Connect to the cloud map

1. Copy `secrets.example.h` to `secrets.h` in this folder. Enter your hotspot
   name/password locally; `secrets.h` is ignored by Git. Keep `SERVER_URL` at
   `https://roadwatchproject.pythonanywhere.com` (no trailing slash).
2. Enable a 2.4 GHz hotspot. On iPhone enable Allow Others to Join and Maximize
   Compatibility. The Mac may stay on a different internet connection; both
   devices access the public cloud website independently.
3. Upload and monitor with the commands above. Leave the board still until
   `READY`; also wait for `WIFI connected` and `CLOUD reachable: HTTPS verified`.
   Network time is synchronized automatically for TLS certificate validation.
4. Open https://roadwatchproject.pythonanywhere.com . Use Pick test location
   on map → Apply test location (or the existing manual location). Manual
   coordinates are simulated; the accelerometer and hotspot do not supply GPS.
   Alternatively use the phone's location with its page open; fixes expire
   after 15 seconds for current-location operations. Timestamped impacts use
   recent GPS history as described below.
5. Make one distinct jolt. Serial should show `COLLISION`, then `CLOUD accepted`
   with the incident/area identifiers. The map polls every 2 seconds. Reports
   within 25 m of an existing area increase that area's count rather than
   necessarily creating a new marker. Do not press Mock collision for this test.

Uploads use `POST /api/hazards` with
`{"source":"ttgo","impact":0.85,"impact_unit":"g","detected_at":"2026-11-27T21:00:00.123Z"}`.
Here `impact` means the absolute acceleration-magnitude deviation from the
measured baseline at the trigger sample. The Reporter freezes a network-synchronized
UTC timestamp at detection, before
queueing or uploading. In phone mode, the server matches real or simulated fixes around that
impact time; manual mode uses the selected test location. The server also stores
its acceptance timestamp and assigns the area using the matched coordinates.
The reporter does not
change the map's location mode or send simulated coordinates on its own.

HTTPS validates the server using ISRG Root X2, downloaded from Let's Encrypt;
no certificate verification bypass is used. `cloud_ca.h` must be updated if the
hosting certificate chain switches to another root. Serial never prints the
hotspot password; ignored build binaries still contain the configured credentials.

Sensing continues while the separate network task handles DNS/TLS/HTTP. Wi-Fi
reconnects automatically. Events detected without Wi-Fi/network time are skipped.
A four-entry RAM queue decouples sensing from uploading; unsent events older than
5 seconds are discarded. Events are not persisted or replayed after an outage.
HTTP 409 can mean missing GPS history, an expired event, or no selected manual
location; the server reason is printed. Failed or uncertain POSTs are
not retried because the server may already have counted them; inspect the map
count before repeating a test. For phone positioning, the server keeps 60 seconds
of fixes, accepts events up
to 30 seconds old, and interpolates bracketing fixes within 5 seconds of impact
or uses a nearest fix within 5 seconds. Missing history is rejected rather than
using arrival-time coordinates. Keep phone sharing active on the same bike.
Manual test locations should remain steady during the bench test. This provides
no exactly-once
delivery guarantee and requires hotspot internet access and functioning NTP/DNS.

Cloud hardware check (2026-11-27): iPhone hotspot connection obtained
172.20.10.2; SNTP completed and the verified HTTPS state request succeeded.
Eight impact uploads received HTTP 201. The live API count increased from
15 to 23 incidents, with a new area (ID 14) containing 8 incidents, orange,
at the existing manual test location. Existing areas/counts were preserved.
The firmware continues reporting while USB serial monitoring is closed.


Impact-time positioning upgrade: deploy the updated backend before uploading
this firmware. The backend adds GPS history and two incident columns without
changing existing rows. The backend automatically saves a pre-upgrade SQLite backup alongside an existing
database before altering its schema. Existing
firmware still works with arrival-time positioning; an old backend ignores the
new timestamp, so upgrading firmware alone does not enable correction. No speed
measurement or brake logic is involved. Five-second phone GPS sampling and GPS
noise still limit precision, especially during turns. Reopen phone sharing or
select a manual test location after server reload, as with previous deployments.


For mock travel, draw/start a route on the webpage; it publishes timestamped
`simulated` fixes every second. A fixed speed or scripts/mock_rider_speed.py can
advance it. Speed alone does not create coordinates. Reporter impacts then match
that route's historical position, while fixed manual test locations keep their
static behavior. The Mock collision button also includes its click timestamp.
The displayed location is labelled simulated, and incidents preserve that source.
