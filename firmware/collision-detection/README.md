# Reporter impact detection

TTGO ESP32 LoRa V1.3 (PCB 20190614), with GY-511 compatible with the
LSM303DLHC accelerometer. Keep the existing wiring:

| GY-511 | TTGO | Wire |
| --- | --- | --- |
| VIN | 3.3V | Red |
| GND | GND | Black |
| SDA | GPIO17 | Green |
| SCL | GPIO16 | Blue |

**TTGO LoRa32 V2.1 (T3 V1.6.1, ESP32-PICO-D4 chip):** GPIO16/17 are wired to the
chip's built-in flash, so the wiring above makes it reboot in a loop (`TG1WDT_SYS_RESET`).
On this board, wire GY-511 **SDA to GPIO21** and **SCL to GPIO22**, sharing the OLED's
I2C bus. The firmware detects the chip and picks these pins (and LoRa reset GPIO23)
automatically. The startup line prints the chip model and pins in use.

The LoRa V1.3 OLED uses GPIO21/22, without a GPIO reset connection. This
sensor bus can use GPIO17/16 independently. No display library is used.
See [LilyGO's V1.3 definitions](https://github.com/Xinyuan-LilyGO/LilyGo-LoRa-Series/blob/master/examples/OLED/SSD1306UiDemo/utilities.h#L143-L181).
Expected 7-bit I2C addresses: accel 0x19, magnetometer 0x1E; only acceleration
is initialized/read. Runtime sampling checks I2C transfer results directly.
[LSM303DLHC datasheet](https://www.st.com/resource/en/datasheet/lsm303dlhc.pdf).

## Run from the repository root

Connect the TTGO over USB:

```sh
make ttgo
```

This compiles, uploads, and opens the serial monitor. The firmware keeps running
after Ctrl-C closes the monitor, and it starts on power-up without a computer.
Run `make ttgo-setup` once to install the libraries, including `LoRa`.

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


## Send impacts to the map (LoRa → rider TTGO → phone)

The Reporter has no Wi-Fi. It sends each impact over LoRa to the rider TTGO
(`firmware/rider-nano`). The rider TTGO forwards it over Bluetooth to the phone
that has the Roadwatch page open and **Connect bike** pressed. The page then posts it:

```
Reporter --LoRa--> rider TTGO --Bluetooth--> phone page --HTTPS--> POST /api/hazards
```

1. Flash both boards. The rider TTGO's Serial should show `LoRa: listening for the Reporter`,
   and the Reporter's should show `LORA ready at 915 MHz`. Both boards must use the same
   frequency (`LORA_FREQUENCY` in `collision-detection.ino` and `rider-nano.ino`): 915 MHz for
   North America, or 868/433 MHz if your boards are those variants (check the label).
2. On the phone, open the site, press **Connect bike**, and set a location (phone
   sharing or **Pick test location on map**).
3. Leave the Reporter still until `READY`, then make one distinct jolt. The Reporter
   prints `COLLISION`, then `LORA impact #N delivered to hub`. The rider TTGO prints
   `Impact from Reporter …`, and the page shows `Reporter impact (… g) added · Area …`.

The page posts the same body as before:
`{"source":"ttgo","impact":0.85,"impact_unit":"g","detected_at":"2026-11-27T21:00:00.123Z"}`.
`impact` is the absolute acceleration-magnitude deviation from the measured
baseline at the trigger sample. Neither TTGO has a real-time clock. The Reporter
sends how many milliseconds ago the impact happened, the rider TTGO keeps that
age up to date, and the phone turns it into `detected_at` using its own clock.
The server then matches phone or simulated GPS history around that time, as before.

Delivery rules:
- **Reporter → rider TTGO:** each impact carries a sequence number and is resent
  up to 5 times until the rider TTGO acknowledges it. The rider TTGO drops repeats,
  so a resend after a lost acknowledgement still counts once. Impacts that are not
  acknowledged within 5 s are dropped.
- **Rider TTGO → phone:** up to 8 impacts wait on the rider TTGO for up to 20 s,
  so a short Bluetooth dropout doesn't lose them. The server rejects impacts older than 30 s.
- **Phone → server:** each impact is posted once. An uncertain or failed POST is not
  retried, because the server may already have counted it. Inspect the map count
  before repeating a test.

When an impact has no time-matched GPS fix, the backend uses the last real phone
fix saved in the current server session and records the placement as `last_saved`.
If no such fix is available, it saves the impact in SQLite's `unlocated_impacts`
table without adding it to map zones or braking.
HTTP 409 can mean an expired event or unavailable location for other report types. The page shows the server's reason. For phone positioning, the server
keeps 60 seconds of fixes, accepts events up to 30 seconds old, and interpolates
between the fixes on either side within 5 seconds of the impact, or uses the nearest
fix within 5 seconds.

Earlier Wi-Fi version, hardware check (2026-11-27): iPhone hotspot connection obtained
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
