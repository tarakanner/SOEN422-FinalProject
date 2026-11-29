// Rider node: measures wheel speed with a reed switch and brakes (servo) when the rider is too fast
// inside an orange/red zone. No Wi-Fi: the rider's phone connects over Bluetooth Low Energy (BLE)
// from the Roadwatch web page, which relays the speed to the server and writes back the zone.
//
//   board --(speed notify)--> phone browser --(POST /api/rider/speed)--> server
//   board <--(zone write)---- phone browser <--(reply: zone)------------- server
#include <ESP32Servo.h>
#include <NimBLEDevice.h>  // Library manager: "NimBLE-Arduino" (2.x)

// ================================================================ Settings
// ---- Brake servo
const int SERVO_PIN = 16;                   // GPIO 16 on the TTGO ESP32
const int SERVO_MIN_US = 544;               // Pulse width at 0 degrees (ESP32Servo default)
const int SERVO_MAX_US = 2400;              // Pulse width at 180 degrees (ESP32Servo default)
const int RELEASED_ANGLE = 90;              // Start / rest position: brake off. Servo goes here at power-up.
const int MAX_BRAKE_ANGLE = 66;             // Fully braked position.
const unsigned long BRAKE_MOVE_MS = 1000;   // Time to reach full brake (eases in, like slowing down).
const unsigned long RELEASE_MOVE_MS = 300;  // Time to release.

// ---- Buzzer (+ leg to BUZZER_PIN, - leg to GND). Beeps while the brake is on.
// Driven with a square wave, so it works with passive piezos and active buzzers alike.
const int BUZZER_PIN = 13;
const int BUZZER_HZ = 2000;                 // Pitch (passive piezo); most are loudest near 2-4 kHz.
const unsigned long BEEP_ON_MS = 150;       // Beep pattern while braking.
const unsigned long BEEP_OFF_MS = 150;

// ---- When to brake
const float BRAKE_SPEED_KMH = 10;           // Brake when faster than this inside an orange/red zone.
const unsigned long ZONE_STALE_MS = 5000;   // Forget the zone if the server hasn't confirmed it lately.

// ---- Override button (push button between OVERRIDE_PIN and GND)
// Holding it down releases the brake and ignores zones, for when the zone data is wrong or out of
// date. Letting go returns to normal zone braking.
const int OVERRIDE_PIN = 12;
const int OVERRIDE_PRESSED_LEVEL = HIGH;    // Pin level while the button is held (flipped for this button's wiring).
const unsigned long BUTTON_DEBOUNCE_MS = 50;

// ---- Wheel speed (reed switch between REED_PIN and GND; a magnet on the wheel closes it once per turn)
const int REED_PIN = 21;
const float WHEEL_CIRCUMFERENCE_M = 2.1;     // Measure yours: roll the wheel one full turn.
const unsigned long DEBOUNCE_US = 40000;     // Ignore contact bounce (caps speed near 190 km/h).
const unsigned long STOPPED_AFTER_MS = 3000; // No pulse for this long means the wheel stopped.
const float MAX_REPORTED_KMH = 100;          // The server rejects anything faster.
// A bike can't speed up faster than this, so bigger jumps (switch bounce) are smoothed out.
// About 2.8 m/s^2, a hard sprint. Slowing down is not limited, so stops show immediately.
const float MAX_ACCEL_KMH_PER_S = 10;
const unsigned long SPEED_FILTER_MS = 100;   // How often the limited speed is updated.

// ---- Bluetooth (must match web/server/static/app.js)
const char *BLE_NAME = "Roadwatch Rider";
const char *SERVICE_UUID = "6f0c1e10-7d2a-4b8e-9c55-2a4e0f7b9d01";
const char *SPEED_UUID = "6f0c1e11-7d2a-4b8e-9c55-2a4e0f7b9d01";  // Read/notify: float32 km/h, little-endian
const char *ZONE_UUID = "6f0c1e12-7d2a-4b8e-9c55-2a4e0f7b9d01";   // Write: 1 byte, 0 none / 1 orange / 2 red

// ---- Reporting
const unsigned long PRINT_INTERVAL_MS = 1000;   // Serial status line.
const unsigned long NOTIFY_INTERVAL_MS = 1000;  // Speed sent to the phone; the server treats it as stale after 5 s.

// ================================================================ State
Servo brakeServo;
bool braking = false;                 // True while the brake is applied.
float currentAngle = RELEASED_ANGLE;  // Updated during moves, so a new move starts from where the servo is.

// Written by the wheel interrupt, guarded by pulseMux.
volatile unsigned long lastPulseUs = 0;
volatile unsigned long pulseIntervalUs = 0;
volatile unsigned long wheelTurns = 0;  // Counts every accepted magnet pass, handy for checking wiring.
portMUX_TYPE pulseMux = portMUX_INITIALIZER_UNLOCKED;

// Written by loop(), read for the Bluetooth notification.
volatile float limitedSpeedKmh = 0;

enum Zone { ZONE_NONE, ZONE_ORANGE, ZONE_RED };
const char *ZONE_NAMES[] = {"none", "ORANGE", "RED"};

// ================================================================ Wheel speed
// Runs on every magnet pass. Stores the time between the last two passes.
void IRAM_ATTR onWheelPulse() {
  unsigned long nowUs = micros();
  portENTER_CRITICAL_ISR(&pulseMux);
  unsigned long gap = nowUs - lastPulseUs;
  if (lastPulseUs == 0 || gap >= DEBOUNCE_US) {
    pulseIntervalUs = lastPulseUs == 0 ? 0 : gap;
    lastPulseUs = nowUs;
    wheelTurns++;
  }
  portEXIT_CRITICAL_ISR(&pulseMux);
}

// Raw speed from the last pulse interval. Can spike when the switch bounces.
float rawSpeedKmh() {
  portENTER_CRITICAL(&pulseMux);
  unsigned long last = lastPulseUs;
  unsigned long interval = pulseIntervalUs;
  portEXIT_CRITICAL(&pulseMux);
  if (interval == 0) return 0;  // Fewer than two passes so far.
  unsigned long sinceUs = micros() - last;
  if (sinceUs > STOPPED_AFTER_MS * 1000UL) return 0;
  // If the next pass is overdue the wheel is slowing, so the elapsed time bounds the speed.
  unsigned long effectiveUs = max(interval, sinceUs);
  return min(WHEEL_CIRCUMFERENCE_M / (effectiveUs / 1e6f) * 3.6f, MAX_REPORTED_KMH);
}

// Follows the raw speed, but rises at most MAX_ACCEL_KMH_PER_S. Falls are not limited.
void updateSpeedFilter() {
  static unsigned long lastUpdate = 0;
  unsigned long nowMs = millis();
  if (nowMs - lastUpdate < SPEED_FILTER_MS) return;
  float seconds = lastUpdate == 0 ? 0 : (nowMs - lastUpdate) / 1000.0f;
  lastUpdate = nowMs;
  limitedSpeedKmh = min(rawSpeedKmh(), limitedSpeedKmh + MAX_ACCEL_KMH_PER_S * seconds);
}

// ================================================================ Bluetooth link and zone
NimBLEServer *bleServer = nullptr;
NimBLECharacteristic *speedChar = nullptr;
volatile Zone reportedZone = ZONE_NONE;  // Zone the phone last wrote.
volatile unsigned long zoneUpdatedMs = 0;
volatile unsigned long zoneWrites = 0;

class ServerCallbacks : public NimBLEServerCallbacks {
  void onConnect(NimBLEServer *, NimBLEConnInfo &info) override {
    Serial.printf("Phone connected: %s\n", info.getAddress().toString().c_str());
  }
  // No link means no zone info: forget it right away so the brake releases. Advertising restarts
  // automatically (advertiseOnDisconnect), so the page can reconnect.
  void onDisconnect(NimBLEServer *, NimBLEConnInfo &, int reason) override {
    zoneUpdatedMs = 0;
    Serial.printf("Phone disconnected (reason %d), advertising again\n", reason);
  }
};

// The phone writes the zone from each server reply, about once a second.
class ZoneCallbacks : public NimBLECharacteristicCallbacks {
  void onWrite(NimBLECharacteristic *chr, NimBLEConnInfo &) override {
    NimBLEAttValue value = chr->getValue();
    if (value.size() != 1 || value[0] > ZONE_RED) return;  // Ignore anything malformed.
    reportedZone = (Zone)value[0];
    zoneUpdatedMs = millis();
    zoneWrites++;
  }
};

void setupBluetooth() {
  NimBLEDevice::init(BLE_NAME);
  bleServer = NimBLEDevice::createServer();
  bleServer->setCallbacks(new ServerCallbacks());
  bleServer->advertiseOnDisconnect(true);
  NimBLEService *service = bleServer->createService(SERVICE_UUID);
  speedChar = service->createCharacteristic(SPEED_UUID, NIMBLE_PROPERTY::READ | NIMBLE_PROPERTY::NOTIFY);
  speedChar->setValue(0.0f);
  NimBLECharacteristic *zoneChar = service->createCharacteristic(ZONE_UUID, NIMBLE_PROPERTY::WRITE | NIMBLE_PROPERTY::WRITE_NR);
  zoneChar->setCallbacks(new ZoneCallbacks());
  service->start();
  NimBLEAdvertising *advertising = NimBLEDevice::getAdvertising();
  advertising->addServiceUUID(SERVICE_UUID);  // The web page filters on this UUID.
  advertising->enableScanResponse(true);      // The 128-bit UUID fills the packet; the name goes in the scan response.
  advertising->setName(BLE_NAME);
  advertising->start();
}

bool phoneConnected() { return bleServer && bleServer->getConnectedCount() > 0; }

// Pushes the filtered speed to the phone once a second.
void notifySpeed() {
  static unsigned long lastNotify = 0;
  if (millis() - lastNotify < NOTIFY_INTERVAL_MS) return;
  lastNotify = millis();
  speedChar->setValue((float)limitedSpeedKmh);
  if (phoneConnected()) speedChar->notify();
}

// The zone the phone last wrote, or none if that answer is too old (phone page closed, server down).
Zone currentZone() {
  return zoneUpdatedMs != 0 && millis() - zoneUpdatedMs < ZONE_STALE_MS ? reportedZone : ZONE_NONE;
}

// ================================================================ Override button
bool overrideHeld = false;  // Debounced button state: true while held down.

bool overrideActive() { return overrideHeld; }

// Polled from loop(). Follows the button once it has been steady for BUTTON_DEBOUNCE_MS.
void checkOverrideButton() {
  static bool lastRead = HIGH;
  static unsigned long changedMs = 0;
  bool reading = digitalRead(OVERRIDE_PIN);
  if (reading != lastRead) {
    lastRead = reading;
    changedMs = millis();
  }
  bool held = reading == OVERRIDE_PRESSED_LEVEL;
  if (millis() - changedMs < BUTTON_DEBOUNCE_MS || held == overrideHeld) return;
  overrideHeld = held;
  Serial.println(held ? "Override held: brake released, zones ignored" : "Override released: zone braking active again");
}

// ================================================================ Brake servo
// Moves the servo from its current angle to a target over a duration, using an ease-out curve:
// it moves quickly at first, then slows down as it approaches the target, like a vehicle braking
// to a stop. updateBrakeServo() advances it from loop(); nothing here blocks.
struct ServoMove {
  bool active;
  float startAngle;
  int targetAngle;
  unsigned long startMs;
  unsigned long durationMs;
} servoMove;

void finishMove(int angle) {
  brakeServo.write(angle);
  currentAngle = angle;
  servoMove.active = false;
}

void startBrakeMove(int targetAngle, unsigned long durationMs) {
  if (fabs(targetAngle - currentAngle) < 0.5) {
    finishMove(targetAngle);
    return;
  }
  servoMove = {true, currentAngle, targetAngle, millis(), durationMs};
}

void updateBrakeServo() {
  if (!servoMove.active) return;
  unsigned long elapsed = millis() - servoMove.startMs;
  if (elapsed >= servoMove.durationMs) {
    finishMove(servoMove.targetAngle);
    return;
  }
  float t = (float)elapsed / servoMove.durationMs;  // 0.0 -> 1.0 progress
  float eased = 1.0 - (1.0 - t) * (1.0 - t);       // quadratic ease-out (decelerating)
  currentAngle = servoMove.startAngle + (servoMove.targetAngle - servoMove.startAngle) * eased;
  // Microseconds give much finer steps than whole degrees -> smoother, quieter motion
  brakeServo.writeMicroseconds(SERVO_MIN_US + (int)round(currentAngle * (SERVO_MAX_US - SERVO_MIN_US) / 180.0));
}

// Brakes only inside an orange or red zone while faster than BRAKE_SPEED_KMH; releases otherwise,
// and always releases while the override button is held.
// Uses the acceleration-limited speed, so switch-bounce spikes can't trigger it.
void runZoneBrake() {
  bool shouldBrake = !overrideActive() && currentZone() != ZONE_NONE && limitedSpeedKmh > BRAKE_SPEED_KMH;
  if (shouldBrake == braking) return;
  braking = shouldBrake;
  startBrakeMove(braking ? MAX_BRAKE_ANGLE : RELEASED_ANGLE, braking ? BRAKE_MOVE_MS : RELEASE_MOVE_MS);
}

// ================================================================ Buzzer
// Uses ESP32Servo's PWM helper so the buzzer gets its own timer and doesn't disturb the servo's 50 Hz signal.
ESP32PWM buzzer;
bool buzzerOn = false;

void setBuzzer(bool on) {
  if (on == buzzerOn) return;
  buzzerOn = on;
  buzzer.write(on ? 512 : 0);  // 50% duty (10-bit) = tone, 0 = silent.
}

// Beeps on/off while braking; silent otherwise.
void updateBuzzer() {
  static unsigned long patternStartMs = 0;
  static bool wasBraking = false;
  if (braking && !wasBraking) patternStartMs = millis();  // Start each braking with a beep.
  wasBraking = braking;
  setBuzzer(braking && (millis() - patternStartMs) % (BEEP_ON_MS + BEEP_OFF_MS) < BEEP_ON_MS);
}

// ================================================================ Serial status
// One line per second from loop().
void printStatus() {
  static unsigned long lastPrint = 0;
  if (millis() - lastPrint < PRINT_INTERVAL_MS) return;
  lastPrint = millis();
  portENTER_CRITICAL(&pulseMux);
  unsigned long turns = wheelTurns;
  portEXIT_CRITICAL(&pulseMux);
  char link[48];
  if (!phoneConnected()) snprintf(link, sizeof link, "BLE: waiting for phone");
  else if (zoneUpdatedMs == 0) snprintf(link, sizeof link, "BLE: phone connected, no zone yet");
  else snprintf(link, sizeof link, "BLE: zone %lus ago (%lu writes)", (millis() - zoneUpdatedMs) / 1000, zoneWrites);
  // Sensor pin: HIGH = magnet away (open), LOW = magnet near (closed). Stuck on one value while
  // the wheel turns means the sensor is not switching (power, wiring or magnet distance).
  char brake[24];
  if (overrideActive()) snprintf(brake, sizeof brake, "OVERRIDE (held)");
  else snprintf(brake, sizeof brake, braking ? "ON" : "off");
  Serial.printf("Speed %5.1f km/h | wheel turns %lu | sensor %s | zone %s | brake %s | %s\n", limitedSpeedKmh,
                turns, digitalRead(REED_PIN) ? "HIGH" : "LOW", ZONE_NAMES[currentZone()], brake, link);
}

// ================================================================ Arduino entry points
void setup() {
  Serial.begin(115200);
  brakeServo.attach(SERVO_PIN, SERVO_MIN_US, SERVO_MAX_US);
  brakeServo.write(RELEASED_ANGLE);
  buzzer.attachPin(BUZZER_PIN, BUZZER_HZ, 10);  // After the servo, so each gets its own timer.
  buzzer.write(0);

  pinMode(REED_PIN, INPUT_PULLUP);
  attachInterrupt(digitalPinToInterrupt(REED_PIN), onWheelPulse, FALLING);
  pinMode(OVERRIDE_PIN, INPUT_PULLUP);

  Serial.printf("\nReed switch on GPIO %d, wheel circumference %.2f m\n", REED_PIN, WHEEL_CIRCUMFERENCE_M);
  Serial.printf("Brakes in orange/red zones above %.0f km/h\n", BRAKE_SPEED_KMH);
  Serial.printf("Override button on GPIO %d: hold to release the brake\n", OVERRIDE_PIN);
  setupBluetooth();
  Serial.printf("Bluetooth: advertising as \"%s\". Open the Roadwatch page and press Connect bike.\n", BLE_NAME);
}

void loop() {
  updateSpeedFilter();
  checkOverrideButton();
  runZoneBrake();
  updateBrakeServo();
  updateBuzzer();
  notifySpeed();
  printStatus();
  delay(5);
}
