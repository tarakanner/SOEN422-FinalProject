"""Pretend to be the rider firmware: POST a changing wheel speed once a second.

Lets you test the web ride simulation ("From rider device (live)") without hardware.
Draw a route and press Start ride on the matching server webpage. This script
sends only speed; the running browser publishes timestamped simulated locations.

    python3 scripts/mock_rider_speed.py                      # local server (make dev)
    python3 scripts/mock_rider_speed.py --url https://roadwatchproject.pythonanywhere.com
    python3 scripts/mock_rider_speed.py --constant 20        # steady 20 km/h

Ctrl+C stops it; the web ride pauses about 5 s later when the speed goes stale.
"""

import argparse
import json
import random
import sys
import time
import urllib.error
import urllib.request

# A short repeating ride: (seconds, start km/h, end km/h). Speeds ramp linearly within each phase.
RIDE = [
    (5, 0, 22),    # pull away
    (10, 22, 25),  # cruise
    (4, 25, 10),   # brake for something
    (3, 10, 0),    # stop
    (3, 0, 0),     # wait at the light
    (6, 0, 30),    # faster stretch
    (6, 30, 30),
    (5, 30, 0),    # come to a stop
]


def ride_speed(elapsed):
    elapsed %= sum(phase[0] for phase in RIDE)
    for seconds, start, end in RIDE:
        if elapsed < seconds:
            speed = start + (end - start) * elapsed / seconds
            # Real reed-switch readings wobble a little while moving.
            return max(0.0, speed + random.uniform(-0.8, 0.8)) if speed > 0 else 0.0
        elapsed -= seconds
    return 0.0


def send(url, speed):
    request = urllib.request.Request(
        url, data=json.dumps({"speed_kmh": round(speed, 2)}).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=5) as response:
        response.read()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://localhost:5050", help="server base URL (default: %(default)s)")
    parser.add_argument("--constant", type=float, metavar="KMH", help="send a steady speed instead of the ride profile")
    args = parser.parse_args()
    if args.constant is not None and not 0 <= args.constant <= 100:
        parser.error("--constant must be between 0 and 100 km/h")
    endpoint = args.url.rstrip("/") + "/api/rider/speed"
    print(f"Sending mock rider speed to {endpoint} every second. Ctrl+C to stop.")
    started = time.monotonic()
    try:
        while True:
            tick = time.monotonic()
            speed = args.constant if args.constant is not None else ride_speed(tick - started)
            try:
                send(endpoint, speed)
                print(f"\r{speed:5.1f} km/h ", end="", flush=True)
            except (urllib.error.URLError, OSError) as error:
                print(f"\nSend failed: {error}", file=sys.stderr)
            time.sleep(max(0.0, 1 - (time.monotonic() - tick)))
    except KeyboardInterrupt:
        print("\nStopped. The web ride will pause once the last speed goes stale (5 s).")


if __name__ == "__main__":
    main()
