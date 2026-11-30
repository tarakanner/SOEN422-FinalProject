#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CLI="${ARDUINO_CLI:-arduino-cli}"
if ! command -v "$CLI" >/dev/null 2>&1; then
  CLI='/Applications/Arduino IDE.app/Contents/Resources/app/lib/backend/resources/arduino-cli'
fi
if [[ ! -x "$CLI" ]] && ! command -v "$CLI" >/dev/null 2>&1; then
  echo 'Arduino CLI not found. Install Arduino IDE or set ARDUINO_CLI.' >&2
  exit 1
fi
export ARDUINO_DIRECTORIES_USER="$ROOT/.arduino/user"
SKETCH="$ROOT/firmware/collision-detection"
BUILD="$ROOT/.arduino/build"
PORT="${2:-${REPORTER_PORT:-}}"
compile() {
  "$CLI" compile --fqbn esp32:esp32:esp32 --build-path "$BUILD" "$SKETCH"
}
require_port() {
  if [[ -z "$PORT" ]]; then
    shopt -s nullglob
    local ports=(/dev/cu.usbserial* /dev/cu.usbmodem*)
    if [[ ${#ports[@]} -eq 1 ]]; then
      PORT="${ports[0]}"
      echo "Using USB port: $PORT"
    else
      echo 'Supply the TTGO USB port explicitly; could not identify one unique USB device.' >&2
      "$CLI" board list
      exit 1
    fi
  fi
}
upload() {
  require_port
  compile
  "$CLI" upload --fqbn esp32:esp32:esp32:UploadSpeed=115200 --port "$PORT" --input-dir "$BUILD" "$SKETCH"
}
monitor() {
  require_port
  exec "$CLI" monitor --port "$PORT" --config baudrate=115200,dtr=off,rts=off
}
case "${1:-compile}" in
  setup)
    "$CLI" core update-index --additional-urls https://espressif.github.io/arduino-esp32/package_esp32_index.json
    "$CLI" core install esp32:esp32@3.3.12 --additional-urls https://espressif.github.io/arduino-esp32/package_esp32_index.json
    "$CLI" lib install 'Adafruit LSM303 Accel@1.1.9' 'Adafruit Unified Sensor@1.1.15' 'Adafruit BusIO@1.17.4' 'LoRa@0.8.0'
    ;;
  ports) "$CLI" board list ;;
  compile) compile ;;
  upload) upload ;;
  monitor) monitor ;;
  run) upload; monitor ;;
  *) echo 'Usage: bash scripts/reporter.sh {setup|ports|compile|upload|monitor|run} [USB_PORT]' >&2; exit 2 ;;
esac
