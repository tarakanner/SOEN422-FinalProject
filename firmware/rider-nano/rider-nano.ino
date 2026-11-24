#include <ArduinoJson.h>
#include <ESP32Servo.h>
#include <HTTPClient.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>

// With secrets.h the board also uploads speed to the server. Without it, it only prints speed to Serial.
#if __has_include("secrets.h")
#include "secrets.h"
#define UPLOAD_SPEED 1
#else
#define UPLOAD_SPEED 0
#pragma message "No secrets.h: offline mode, speed is printed to Serial only. Copy secrets.example.h to enable uploads."
#endif

// ---------------------------------------------------------------- Brake servo
const int SERVO_PIN = 16;  // GPIO 16 on the TTGO ESP32
const int SERVO_MIN_US = 544;   // pulse width at 0 degrees (ESP32Servo default)
const int SERVO_MAX_US = 2400;  // pulse width at 180 degrees (ESP32Servo default)
const int RELEASED_ANGLE = 90;    // Start / rest position: brake off. Servo goes here at power-up.
const int MAX_BRAKE_ANGLE = 66;  // Fully braked position.
const float BRAKE_SPEED_KMH = 10;          // Brake when faster than this inside an orange/red zone.
const unsigned long ZONE_STALE_MS = 5000;  // Forget the zone if the server hasn't confirmed it lately.
const unsigned long BRAKE_MOVE_MS = 1000;  // Time to reach full brake (eases in, like slowing down).
const unsigned long RELEASE_MOVE_MS = 300; // Time to release.

// ---------------------------------------------------------------- Wheel speed
// Reed switch between REED_PIN and GND; a magnet on the wheel closes it once per turn.
const int REED_PIN = 21;
const float WHEEL_CIRCUMFERENCE_M = 2.1;     // Measure yours: roll the wheel one full turn.
const unsigned long DEBOUNCE_US = 40000;     // Ignore contact bounce (caps speed near 190 km/h).
const unsigned long STOPPED_AFTER_MS = 3000; // No pulse for this long means the wheel stopped.
const float MAX_REPORTED_KMH = 100;          // The server rejects anything faster.
// A bike can't speed up faster than this, so bigger jumps (switch bounce) are smoothed out.
// About 2.8 m/s^2, a hard sprint. Slowing down is not limited, so stops show immediately.
const float MAX_ACCEL_KMH_PER_S = 10;
const unsigned long SPEED_FILTER_MS = 100;   // How often the limited speed is updated.

// ---------------------------------------------------------------- Reporting
const unsigned long PRINT_INTERVAL_MS = 1000;   // Serial speed line.
const unsigned long REPORT_INTERVAL_MS = 1000;  // Server upload; it treats speed as stale after 5 s.
#if UPLOAD_SPEED
const char *SPEED_URL = SERVER_URL "/api/rider/speed";
#endif

Servo brakeServo;
bool braking = false;  // True while the speed brake is applied.
float currentAngle = RELEASED_ANGLE;  // Updated during moves, so a new move starts from where the servo is.

volatile unsigned long lastPulseUs = 0;
volatile unsigned long pulseIntervalUs = 0;
volatile unsigned long wheelTurns = 0;  // Counts every accepted magnet pass, handy for checking wiring.
portMUX_TYPE pulseMux = portMUX_INITIALIZER_UNLOCKED;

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
  if (last == 0 || interval == 0) return 0;
  unsigned long sinceUs = micros() - last;
  if (sinceUs > STOPPED_AFTER_MS * 1000UL) return 0;
  // If the next pass is overdue the wheel is slowing, so the elapsed time bounds the speed.
  unsigned long effectiveUs = max(interval, sinceUs);
  float speed = WHEEL_CIRCUMFERENCE_M / (effectiveUs / 1e6) * 3.6;
  return min(speed, MAX_REPORTED_KMH);
}

volatile float limitedSpeedKmh = 0;  // Written by loop(), read by the upload task (float writes are atomic).

// Called from loop(): follows the raw speed, but rises at most MAX_ACCEL_KMH_PER_S.
void updateSpeedFilter() {
  static unsigned long lastUpdate = 0;
  unsigned long nowMs = millis();
  if (nowMs - lastUpdate < SPEED_FILTER_MS) return;
  float seconds = lastUpdate == 0 ? 0 : (nowMs - lastUpdate) / 1000.0;
  lastUpdate = nowMs;
  float raw = rawSpeedKmh();
  float speed = limitedSpeedKmh;
  limitedSpeedKmh = raw <= speed ? raw : min(raw, speed + MAX_ACCEL_KMH_PER_S * seconds);
}

float currentSpeedKmh() {
  return limitedSpeedKmh;
}

#if UPLOAD_SPEED
// Zone the server says the device is in: 0 = none/yellow, 1 = orange, 2 = red.
volatile int zoneLevel = 0;
volatile unsigned long zoneUpdatedMs = 0;
volatile int lastUploadStatus = 0;  // HTTP status of the last upload (200 = OK, negative = network error).
volatile unsigned long uploadsOk = 0;

// POSTs {"speed_kmh": x} to the server. Kept-alive connections avoid a TLS handshake every second.
void sendSpeed(float speedKmh) {
  static WiFiClientSecure secureClient;
  static WiFiClient plainClient;
  static HTTPClient http;
  static bool configured = false;
  bool https = strncmp(SPEED_URL, "https://", 8) == 0;
  if (!configured) {
    // Demo shortcut: encrypt but skip certificate checks. Pin the server's root CA for real use.
    secureClient.setInsecure();
    http.setReuse(true);
    http.setConnectTimeout(3000);
    http.setTimeout(3000);
    configured = true;
  }
  bool started = https ? http.begin(secureClient, SPEED_URL) : http.begin(plainClient, SPEED_URL);
  if (!started) {
    Serial.println("Speed upload: invalid SERVER_URL");
    return;
  }
  http.addHeader("Content-Type", "application/json");
  char body[32];
  snprintf(body, sizeof body, "{\"speed_kmh\":%.2f}", speedKmh);
  int status = http.POST(body);
  lastUploadStatus = status;
  if (status == 200) {
    uploadsOk++;
    // Reply: {"rider": {...}, "zone": null | {"area_id": 3, "status": "orange" | "red"}}
    JsonDocument reply;
    if (deserializeJson(reply, http.getString()) == DeserializationError::Ok) {
      const char *zone = reply["zone"]["status"] | "";
      zoneLevel = strcmp(zone, "red") == 0 ? 2 : strcmp(zone, "orange") == 0 ? 1 : 0;
      zoneUpdatedMs = millis();
    }
  }
  if (status != 200) {
    Serial.printf("Speed upload failed (%d): %s\n", status,
                  status < 0 ? http.errorToString(status).c_str() : http.getString().c_str());
  }
  http.end();
}

// Runs on the other core so slow network calls never stall the servo motion in loop().
void reportTask(void *) {
  bool wasConnected = false;
  for (;;) {
    unsigned long started = millis();
    float speed = currentSpeedKmh();
    bool connected = WiFi.status() == WL_CONNECTED;
    if (connected != wasConnected) {
      Serial.println(connected ? "Wi-Fi connected: " + WiFi.localIP().toString() : String("Wi-Fi lost, reconnecting..."));
      wasConnected = connected;
    }
    if (connected) sendSpeed(speed);
    unsigned long spent = millis() - started;
    vTaskDelay(pdMS_TO_TICKS(spent < REPORT_INTERVAL_MS ? REPORT_INTERVAL_MS - spent : 10));
  }
}
#endif

// Prints one status line per second from loop(), so a slow upload never delays it.
void printSpeed() {
  static unsigned long nextPrint = 0;
  if ((long)(millis() - nextPrint) < 0) return;
  nextPrint = millis() + PRINT_INTERVAL_MS;
  portENTER_CRITICAL(&pulseMux);
  unsigned long turns = wheelTurns;
  portEXIT_CRITICAL(&pulseMux);
#if UPLOAD_SPEED
  char link[48];
  if (WiFi.status() != WL_CONNECTED) snprintf(link, sizeof link, "Wi-Fi not connected");
  else if (lastUploadStatus == 0) snprintf(link, sizeof link, "online, first upload pending");
  else if (lastUploadStatus == 200) snprintf(link, sizeof link, "sent OK (%lu total)", uploadsOk);
  else snprintf(link, sizeof link, "upload failed (%d)", lastUploadStatus);
#else
  const char *link = "offline mode";
#endif
  // Sensor pin: HIGH = magnet away (open), LOW = magnet near (closed). Stuck on one value while
  // the wheel turns means the sensor is not switching (power, wiring or magnet distance).
  const char *zones[] = {"none", "ORANGE", "RED"};
  Serial.printf("Speed %5.1f km/h | wheel turns %lu | sensor %s | zone %s | brake %s | %s\n", currentSpeedKmh(),
                turns, digitalRead(REED_PIN) ? "HIGH" : "LOW", zones[currentZoneLevel()], braking ? "ON" : "off", link);
}

// ---------------------------------------------------------------- Non-blocking servo motion
// Turns the servo from its current angle to a target over a duration, using an ease-out curve:
// it moves quickly at first, then slows down as it approaches the target, like a vehicle braking
// to a stop. Call updateBrakeServo() from loop(); it never blocks.
struct ServoMove {
  bool active;
  float startAngle;
  int targetAngle;
  unsigned long startMs;
  unsigned long durationMs;
} servoMove = {false, 0, 0, 0, 0};

void startBrakeMove(int targetAngle, unsigned long durationMs) {
  // Stay between the released and braked positions (works whichever one is larger).
  targetAngle = constrain(targetAngle, min(RELEASED_ANGLE, MAX_BRAKE_ANGLE), max(RELEASED_ANGLE, MAX_BRAKE_ANGLE));
  if (fabs(targetAngle - currentAngle) < 0.5 || durationMs == 0) {
    brakeServo.write(targetAngle);
    currentAngle = targetAngle;
    servoMove.active = false;
    return;
  }
  servoMove = {true, currentAngle, targetAngle, millis(), durationMs};
}

void updateBrakeServo() {
  if (!servoMove.active) return;
  unsigned long elapsed = millis() - servoMove.startMs;
  if (elapsed >= servoMove.durationMs) {
    brakeServo.write(servoMove.targetAngle);
    currentAngle = servoMove.targetAngle;
    servoMove.active = false;
    return;
  }
  float t = (float)elapsed / servoMove.durationMs;  // 0.0 -> 1.0 progress
  float eased = 1.0 - (1.0 - t) * (1.0 - t);       // quadratic ease-out (decelerating)
  float angle = servoMove.startAngle + (servoMove.targetAngle - servoMove.startAngle) * eased;
  currentAngle = angle;
  // Microseconds give much finer steps than whole degrees -> smoother, quieter motion
  brakeServo.writeMicroseconds(SERVO_MIN_US + (int)round(angle * (SERVO_MAX_US - SERVO_MIN_US) / 180.0));
}

// Zone level the server last reported, or 0 if that answer is too old (or there is no Wi-Fi).
int currentZoneLevel() {
#if UPLOAD_SPEED
  if (zoneUpdatedMs != 0 && millis() - zoneUpdatedMs < ZONE_STALE_MS) return zoneLevel;
#endif
  return 0;
}

// Brakes only inside an orange or red zone while faster than BRAKE_SPEED_KMH; releases otherwise.
// Uses the acceleration-limited speed, so switch-bounce spikes can't trigger it.
void runZoneBrake() {
  bool shouldBrake = currentZoneLevel() > 0 && currentSpeedKmh() > BRAKE_SPEED_KMH;
  if (shouldBrake == braking) return;
  braking = shouldBrake;
  startBrakeMove(braking ? MAX_BRAKE_ANGLE : RELEASED_ANGLE, braking ? BRAKE_MOVE_MS : RELEASE_MOVE_MS);
}

void setup() {
  Serial.begin(115200);
  brakeServo.attach(SERVO_PIN, SERVO_MIN_US, SERVO_MAX_US);
  brakeServo.write(RELEASED_ANGLE);

  pinMode(REED_PIN, INPUT_PULLUP);
  attachInterrupt(digitalPinToInterrupt(REED_PIN), onWheelPulse, FALLING);

  Serial.printf("\nReed switch on GPIO %d, wheel circumference %.2f m\n", REED_PIN, WHEEL_CIRCUMFERENCE_M);
  Serial.printf("Brakes in orange/red zones above %.0f km/h\n", BRAKE_SPEED_KMH);
#if UPLOAD_SPEED
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.printf("Connecting to Wi-Fi \"%s\", reporting to %s\n", WIFI_SSID, SPEED_URL);
  xTaskCreatePinnedToCore(reportTask, "speedReport", 12288, nullptr, 1, nullptr, 0);
#else
  Serial.println("Offline mode (no secrets.h): printing speed only. No zone info, so it never brakes.");
#endif

  delay(500);
}

void loop() {
  updateSpeedFilter();
  runZoneBrake();
  updateBrakeServo();
  printSpeed();
  delay(5);
}
