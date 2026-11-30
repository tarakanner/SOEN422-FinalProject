#include <Wire.h>
#include <Adafruit_LSM303_Accel.h>
#include <math.h>
#include <LoRa.h>  // Library manager: "LoRa" by Sandeep Mistry
#include <SPI.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/task.h>

// TTGO LoRa32 V1.3 uses a plain ESP32. The newer LoRa32 V2.1 (T3 V1.6.1) uses an ESP32-PICO-D4, whose
// GPIO16/17 are wired to its built-in flash: using them for anything else crashes the board.
inline bool isPicoD4Board() { return strstr(ESP.getChipModel(), "PICO") != nullptr; }

// Radio transport to the rider TTGO.
namespace {
// TTGO LoRa32 radio wiring (SX1276 on SPI). Same on V1.3 and V2.1 except reset: 14 on V1.3, 23 on V2.1.
constexpr int LORA_SCK = 5, LORA_MISO = 19, LORA_MOSI = 27, LORA_CS = 18, LORA_IRQ = 26;

// ---- Link protocol: must match firmware/rider-nano/rider-nano.ino
constexpr long LORA_FREQUENCY = 915E6;  // North America. Use 868E6 / 433E6 if your boards are those variants.
constexpr uint8_t MAGIC0 = 'R', MAGIC1 = 'W';
constexpr uint8_t TYPE_IMPACT = 1, TYPE_ACK = 2;
// Impact: R W 1 id(2) seq(2) deviation_mg(2) age_ms(2)   ACK: R W 2 id(2) seq(2)   (little-endian)
constexpr size_t IMPACT_LEN = 11, ACK_LEN = 7;

constexpr uint32_t MAX_EVENT_AGE_MS = 5000;  // Give up on an impact the hub hasn't acknowledged by then.
constexpr uint32_t ACK_TIMEOUT_MS = 300;     // Hub replies within ~50 ms; allow for airtime and its loop.
constexpr int MAX_ATTEMPTS = 5;

struct Impact {
  float deviationG;
  uint32_t detectedMs;
};
QueueHandle_t impacts = nullptr;
uint16_t reporterId = 0;
uint16_t nextSeq = 0;

void put16(uint8_t *at, uint16_t value) {
  at[0] = value & 0xFF;
  at[1] = value >> 8;
}
uint16_t get16(const uint8_t *at) { return at[0] | (at[1] << 8); }

void sendImpact(uint16_t seq, float deviationG, uint32_t ageMs) {
  uint8_t packet[IMPACT_LEN] = {MAGIC0, MAGIC1, TYPE_IMPACT};
  put16(packet + 3, reporterId);
  put16(packet + 5, seq);
  put16(packet + 7, (uint16_t)min(deviationG * 1000.0f + 0.5f, 65535.0f));
  put16(packet + 9, (uint16_t)min(ageMs, (uint32_t)65535));
  LoRa.beginPacket();
  LoRa.write(packet, sizeof packet);
  LoRa.endPacket();  // Blocks for the airtime (~40 ms); fine on this task.
}

bool waitForAck(uint16_t seq, uint32_t timeoutMs) {
  const uint32_t started = millis();
  while (millis() - started < timeoutMs) {
    const int size = LoRa.parsePacket();
    if (size == ACK_LEN) {
      uint8_t packet[ACK_LEN];
      LoRa.readBytes(packet, sizeof packet);
      if (packet[0] == MAGIC0 && packet[1] == MAGIC1 && packet[2] == TYPE_ACK &&
          get16(packet + 3) == reporterId && get16(packet + 5) == seq) return true;
    } else if (size > 0) {
      while (LoRa.available()) LoRa.read();  // Someone else's packet.
    }
    vTaskDelay(pdMS_TO_TICKS(2));
  }
  return false;
}

// Runs on the other core so radio waits never delay the 100 Hz sensor loop.
// Retries are safe: the hub drops repeats of the same sequence number, so an impact counts once.
void loraTask(void *) {
  for (;;) {
    Impact impact;
    if (xQueueReceive(impacts, &impact, portMAX_DELAY) != pdTRUE) continue;
    const uint16_t seq = nextSeq++;
    bool acked = false;
    int attempt = 0;
    while (!acked && attempt < MAX_ATTEMPTS) {
      const uint32_t age = millis() - impact.detectedMs;
      if (age > MAX_EVENT_AGE_MS) break;
      ++attempt;
      sendImpact(seq, impact.deviationG, age);
      acked = waitForAck(seq, ACK_TIMEOUT_MS);
      if (!acked) vTaskDelay(pdMS_TO_TICKS(random(20, 150)));  // Back off so retries don't collide.
    }
    if (acked) Serial.printf("LORA impact #%u delivered to hub (attempt %d)\n", seq, attempt);
    else Serial.printf("LORA impact #%u not acknowledged after %d attempts; dropped. Is the rider TTGO on?\n", seq, attempt);
  }
}
} // namespace

void startLoraLink() {
  SPI.begin(LORA_SCK, LORA_MISO, LORA_MOSI, LORA_CS);
  LoRa.setPins(LORA_CS, isPicoD4Board() ? 23 : 14, LORA_IRQ);
  if (!LoRa.begin(LORA_FREQUENCY)) {
    Serial.println("LORA disabled: radio not found. Impacts stay in serial only.");
    return;
  }
  LoRa.enableCrc();
  reporterId = (uint16_t)ESP.getEfuseMac();
  nextSeq = (uint16_t)esp_random();  // A reboot must not reuse the hub's last-seen sequence number.
  impacts = xQueueCreate(4, sizeof(Impact));
  if (!impacts || xTaskCreatePinnedToCore(loraTask, "loraLink", 4096, nullptr, 1, nullptr, 0) != pdPASS) {
    Serial.println("LORA disabled: could not start radio task.");
    impacts = nullptr;
    return;
  }
  Serial.printf("LORA ready at %.0f MHz, reporter id %04X. Impacts go to the rider TTGO.\n",
                LORA_FREQUENCY / 1e6, reporterId);
}

void queueImpact(float deviationG, uint32_t detectedMs) {
  if (!impacts) {
    Serial.println("LORA skipped: radio not ready. Impact remains in serial only.");
    return;
  }
  const Impact impact{deviationG, detectedMs};
  if (xQueueSend(impacts, &impact, 0) != pdTRUE) Serial.println("LORA skipped: send queue full.");
}

// Accelerometer sampling and impact detection.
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
