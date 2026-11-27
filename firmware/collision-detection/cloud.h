#pragma once
#include <Arduino.h>

void startCloudReporting();
void queueImpact(float deviationG, uint32_t detectedMs);
