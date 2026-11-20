#include <ESP32Servo.h>
#include <HTTPClient.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>

#if __has_include("secrets.h")
#include "secrets.h"
#else
#error "Copy secrets.example.h to secrets.h in this folder and fill in your Wi-Fi and server details."
#endif

// ---------------------------------------------------------------- Brake servo
const int SERVO_PIN = 16;  // GPIO 16 on the TTGO ESP32
const int SERVO_MIN_US = 544;   // pulse width at 0 degrees (ESP32Servo default)
const int SERVO_MAX_US = 2400;  // pulse width at 180 degrees (ESP32Servo default)
const int MAX_BRAKE_ANGLE = 30;

// ---------------------------------------------------------------- Wheel speed
// Reed switch between REED_PIN and GND; a magnet on the wheel closes it once per turn.
const int REED_PIN = 17;
const float WHEEL_CIRCUMFERENCE_M = 2.1;     // Measure yours: roll the wheel one full turn.
const unsigned long DEBOUNCE_US = 40000;     // Ignore contact bounce (caps speed near 190 km/h).
const unsigned long STOPPED_AFTER_MS = 3000; // No pulse for this long means the wheel stopped.
const float MAX_REPORTED_KMH = 100;          // The server rejects anything faster.

// ---------------------------------------------------------------- Reporting
const unsigned long REPORT_INTERVAL_MS = 1000;  // Server treats speed as stale after 5 s.
const char *SPEED_URL = SERVER_URL "/api/rider/speed";

Servo brakeServo;
int currentAngle = 0;

volatile unsigned long lastPulseUs = 0;
volatile unsigned long pulseIntervalUs = 0;
portMUX_TYPE pulseMux = portMUX_INITIALIZER_UNLOCKED;

// Runs on every magnet pass. Stores the time between the last two passes.
void IRAM_ATTR onWheelPulse() {
  unsigned long nowUs = micros();
  portENTER_CRITICAL_ISR(&pulseMux);
  unsigned long gap = nowUs - lastPulseUs;
  if (lastPulseUs == 0 || gap >= DEBOUNCE_US) {
    pulseIntervalUs = lastPulseUs == 0 ? 0 : gap;
    lastPulseUs = nowUs;
  }
  portEXIT_CRITICAL_ISR(&pulseMux);
}

float currentSpeedKmh() {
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
    Serial.printf("Speed %.1f km/h\n", speed);
    if (connected) sendSpeed(speed);
    unsigned long spent = millis() - started;
    vTaskDelay(pdMS_TO_TICKS(spent < REPORT_INTERVAL_MS ? REPORT_INTERVAL_MS - spent : 10));
  }
}

// ---------------------------------------------------------------- Non-blocking servo motion
// Turns the servo from its current angle to a target over a duration, using an ease-out curve:
// it moves quickly at first, then slows down as it approaches the target, like a vehicle braking
// to a stop. Call updateBrakeServo() from loop(); it never blocks.
struct ServoMove {
  bool active;
  int startAngle;
  int targetAngle;
  unsigned long startMs;
  unsigned long durationMs;
} servoMove = {false, 0, 0, 0, 0};

void startBrakeMove(int targetAngle, unsigned long durationMs) {
  targetAngle = constrain(targetAngle, 0, MAX_BRAKE_ANGLE);
  if (targetAngle == currentAngle || durationMs == 0) {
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
  // Microseconds give much finer steps than whole degrees -> smoother, quieter motion
  brakeServo.writeMicroseconds(SERVO_MIN_US + (int)round(angle * (SERVO_MAX_US - SERVO_MIN_US) / 180.0));
}

// Demo cycle (unchanged behaviour): brake over 2 s, hold 1 s, release over 0.1 s, hold 1 s, repeat.
struct DemoStep {
  int angle;
  unsigned long moveMs;
  unsigned long holdMs;
};
const DemoStep BRAKE_DEMO[] = {{MAX_BRAKE_ANGLE, 2000, 1000}, {0, 100, 1000}};
const int BRAKE_DEMO_STEPS = sizeof(BRAKE_DEMO) / sizeof(BRAKE_DEMO[0]);

void runBrakeDemo() {
  static int step = -1;
  static bool holding = false;
  static unsigned long holdUntil = 0;
  if (servoMove.active) return;
  if (step >= 0 && !holding) {  // The last move just finished: start its hold.
    holding = true;
    holdUntil = millis() + BRAKE_DEMO[step].holdMs;
  }
  if (holding && (long)(millis() - holdUntil) < 0) return;
  holding = false;
  step = (step + 1) % BRAKE_DEMO_STEPS;
  startBrakeMove(BRAKE_DEMO[step].angle, BRAKE_DEMO[step].moveMs);
}

void setup() {
  Serial.begin(115200);
  brakeServo.attach(SERVO_PIN, SERVO_MIN_US, SERVO_MAX_US);
  brakeServo.write(currentAngle);

  pinMode(REED_PIN, INPUT_PULLUP);
  attachInterrupt(digitalPinToInterrupt(REED_PIN), onWheelPulse, FALLING);

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.printf("Connecting to Wi-Fi \"%s\", reporting to %s\n", WIFI_SSID, SPEED_URL);
  xTaskCreatePinnedToCore(reportTask, "speedReport", 12288, nullptr, 1, nullptr, 0);

  delay(500);
}

void loop() {
  updateBrakeServo();
  runBrakeDemo();
  delay(5);
}
