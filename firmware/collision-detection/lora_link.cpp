#include "lora_link.h"
#include <LoRa.h>  // Library manager: "LoRa" by Sandeep Mistry
#include <SPI.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/task.h>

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
