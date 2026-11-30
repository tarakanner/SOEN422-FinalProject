#include <Wire.h>
#include <Adafruit_LSM303_Accel.h>
#include <math.h>
#include "lora_link.h"

// GY-511 I2C pins, chosen at startup for the board:
// - TTGO LoRa V1.3 (20190614): SDA 17 (green), SCL 16 (blue), the original wiring.
// - TTGO LoRa32 V2.1 / ESP32-PICO-D4: 16/17 belong to the built-in flash, so the sensor shares the
//   OLED's I2C bus instead: SDA 21, SCL 22 (accelerometer 0x19 and OLED 0x3C don't clash).
int sensorSda = 17;
int sensorScl = 16;
constexpr uint32_t SAMPLE_MS = 10; // Approximately 100 Hz
constexpr uint32_t PRINT_MS = 200;
constexpr uint32_t COOLDOWN_MS = 1000;
constexpr unsigned CALIBRATION_SAMPLES = 200;
constexpr float IMPACT_THRESHOLD_G = 0.75f; // Starting value, tune experimentally
constexpr float REARM_THRESHOLD_G = 0.20f;

Adafruit_LSM303_Accel_Unified accel(422);
bool sensorReady = false;
bool calibrated = false;
bool impactLatched = false;
bool hasCollision = false;
uint32_t lastSample = 0, lastPrint = 0, lastCollision = 0, lastError = 0;
unsigned calibrationCount = 0;
float calibrationSum = 0, calibrationMin = 100, calibrationMax = 0;
float baselineG = 1, peakDeviationG = 0;

void clearCalibration() {
  calibrated = false;
  calibrationCount = 0;
  calibrationSum = 0;
  calibrationMin = 100;
  calibrationMax = 0;
  peakDeviationG = 0;
  impactLatched = false;
}

// Explicitly check every transfer: the library's getEvent() does not report
// bus failures, which could otherwise be mistaken for a zero-g impact.
bool readRegisters(uint8_t reg, uint8_t *data, size_t length) {
  Wire.beginTransmission(LSM303_ADDRESS_ACCEL);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom(LSM303_ADDRESS_ACCEL, length) != length) return false;
  for (size_t i = 0; i < length; ++i) data[i] = Wire.read();
  return true;
}

void setup() {
  Serial.begin(115200);
  startLoraLink();
  if (isPicoD4Board()) {
    sensorSda = 21;
    sensorScl = 22;
  }
  Wire.begin(sensorSda, sensorScl, 100000);
  Wire.setTimeOut(20);
  Serial.printf("\nRoadwatch Reporter on %s: impact detection; SDA=%d SCL=%d\n", ESP.getChipModel(), sensorSda, sensorScl);
  Serial.println("Send r to recalibrate, t to send a test impact over LoRa. Keep the breadboard still at startup.");
  for (uint8_t address = 8; address < 120; ++address) {
    Wire.beginTransmission(address);
    if (Wire.endTransmission() == 0) Serial.printf("I2C device: 0x%02X\n", address);
  }
  if (!accel.begin()) {
    Serial.println("ERROR: compatible accelerometer not found at 0x19. Check wiring and RESET.");
    return;
  }
  // Library begin enables 100 Hz XYZ (CTRL_REG1_A=0x57).
  // CTRL_REG4_A: block data update, +/-8g range, high resolution (12 bits).
  Wire.beginTransmission(LSM303_ADDRESS_ACCEL);
  Wire.write(0x23);
  Wire.write(0xA8);
  const bool configured = Wire.endTransmission() == 0;
  uint8_t control[4];
  if (!configured || !readRegisters(0x20 | 0x80, control, 4) ||
      control[0] != 0x57 || control[3] != 0xA8) {
    Serial.println("ERROR: sensor configuration failed. Check wiring and RESET.");
    return;
  }
  sensorReady = true;
  Serial.println("Sensor ready: 100 Hz, +/-8g. Calibrating from 200 stationary samples (~2s).");
  lastSample = millis();
}

void loop() {
  if (Serial.available()) {
    const int command = Serial.read();
    if (command == 'r') {
      clearCalibration();
      Serial.println("Recalibrating: keep the board still.");
    } else if (command == 't') {
      // Link test without the sensor: a fake 1.0 g impact. It reaches the map like a real one.
      Serial.println("TEST impact 1.000g queued for LoRa.");
      queueImpact(1.0f, millis());
    }
  }
  const uint32_t now = millis();
  if (!sensorReady || now - lastSample < SAMPLE_MS) return;
  lastSample = now; // Skip missed slots instead of replaying stale readings.

  uint8_t status, raw[6];
  if (!readRegisters(0x27, &status, 1) ||
      ((status & 0x08) && !readRegisters(0x28 | 0x80, raw, 6))) {
    clearCalibration();
    if (now - lastError >= 1000) {
      lastError = now;
      Serial.println("ERROR: I2C read failed; detection suspended, recalibrating when data returns.");
    }
    return;
  }
  if (!(status & 0x08)) return; // Only process fresh XYZ data.

  // LSM303DLHC +/-8g high resolution: signed left-aligned 12-bit, 4 mg/LSB.
  const float x = (static_cast<int16_t>((raw[1] << 8) | raw[0]) / 16) * 0.004f;
  const float y = (static_cast<int16_t>((raw[3] << 8) | raw[2]) / 16) * 0.004f;
  const float z = (static_cast<int16_t>((raw[5] << 8) | raw[4]) / 16) * 0.004f;
  const float magnitude = sqrtf(x*x + y*y + z*z);

  if (!calibrated) {
    calibrationMin = fminf(calibrationMin, magnitude);
    calibrationMax = fmaxf(calibrationMax, magnitude);
    // Reject moving/unreasonable calibration windows, including a disconnected
    // or nonresponsive device returning zeros. Permit the observed ~1.11g bias.
    if (magnitude < 0.7f || magnitude > 1.3f ||
        calibrationMax - calibrationMin > 0.15f) {
      clearCalibration();
    } else {
      calibrationSum += magnitude;
      if (++calibrationCount >= CALIBRATION_SAMPLES) {
        baselineG = calibrationSum / calibrationCount;
        calibrated = true;
        Serial.printf("READY baseline=%.3fg threshold=%.2fg cooldown=%lums\n",
                      baselineG, IMPACT_THRESHOLD_G, (unsigned long)COOLDOWN_MS);
      }
    }
  } else {
    const float deviation = fabsf(magnitude - baselineG);
    peakDeviationG = fmaxf(peakDeviationG, deviation);
    if (deviation < REARM_THRESHOLD_G) impactLatched = false;
    if (!impactLatched && deviation >= IMPACT_THRESHOLD_G) {
      impactLatched = true;
      if (!hasCollision || now - lastCollision >= COOLDOWN_MS) {
        hasCollision = true;
        lastCollision = now;
        Serial.printf("\n========== COLLISION DETECTED ==========\n"
                      "COLLISION t=%lums magnitude=%.3fg deviation=%.3fg\n"
                      "========================================\n\n",
                      (unsigned long)now, magnitude, deviation);
        queueImpact(deviation, now);
      }
    }
  }
  if (now - lastPrint >= PRINT_MS) {
    lastPrint = now;
    Serial.printf("ACCEL x=%.3fg y=%.3fg z=%.3fg total=%.3fg peak_dev=%.3fg %s\n",
                  x, y, z, magnitude, peakDeviationG, calibrated ? "ARMED" : "CALIBRATING");
    peakDeviationG = 0;
  }
}
