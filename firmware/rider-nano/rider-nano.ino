#include <ESP32Servo.h>

const int SERVO_PIN = 16;  // GPIO 16 on the TTGO ESP32
const int SERVO_MIN_US = 544;   // pulse width at 0 degrees (ESP32Servo default)
const int SERVO_MAX_US = 2400;  // pulse width at 180 degrees (ESP32Servo default)
const int MAX_BRAKE_ANGLE = 30;

Servo brakeServo;
int currentAngle = 0;

// Slowly turns the servo from its current angle to targetAngle over durationMs,
// using an ease-out curve: it moves quickly at first, then slows down as it
// approaches the target, like a vehicle braking to a stop.
void brakeServoTo(int targetAngle, unsigned long durationMs) {
  targetAngle = constrain(targetAngle, 0, MAX_BRAKE_ANGLE);
  int startAngle = currentAngle;
  int delta = targetAngle - startAngle;
  if (delta == 0 || durationMs == 0) {
    brakeServo.write(targetAngle);
    currentAngle = targetAngle;
    return;
  }

  const unsigned long STEP_MS = 20;  
  unsigned long startTime = millis();
  unsigned long elapsed = 0;

  while (elapsed < durationMs) {
    float t = (float)elapsed / durationMs;   // 0.0 -> 1.0 progress
    float eased = 1.0 - (1.0 - t) * (1.0 - t); // quadratic ease-out (decelerating)
    float angle = startAngle + delta * eased;
    // Microseconds give much finer steps than whole degrees -> smoother, quieter motion
    int us = SERVO_MIN_US + (int)round(angle * (SERVO_MAX_US - SERVO_MIN_US) / 180.0);
    brakeServo.writeMicroseconds(us);
    delay(STEP_MS);
    elapsed = millis() - startTime;
  }

  brakeServo.write(targetAngle);  
  currentAngle = targetAngle;
}

void setup() {
  brakeServo.attach(SERVO_PIN, SERVO_MIN_US, SERVO_MAX_US);
  brakeServo.write(currentAngle);
  delay(500);
}

void loop() {
  brakeServoTo(MAX_BRAKE_ANGLE, 2000);  
  delay(1000);
  brakeServoTo(0, 100);
  delay(1000);
}
