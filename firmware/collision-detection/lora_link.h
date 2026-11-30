#pragma once
#include <Arduino.h>

// TTGO LoRa32 V1.3 uses a plain ESP32. The newer LoRa32 V2.1 (T3 V1.6.1) uses an ESP32-PICO-D4, whose
// GPIO16/17 are wired to its built-in flash: using them for anything else crashes the board.
inline bool isPicoD4Board() { return strstr(ESP.getChipModel(), "PICO") != nullptr; }

// Sends detected impacts over LoRa to the Rider TTGO, which forwards them to the phone over Bluetooth.
void startLoraLink();
void queueImpact(float deviationG, uint32_t detectedMs);
