#include "cloud.h"
#include "cloud_ca.h"
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <time.h>
#include <sys/time.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/task.h>

#if __has_include("secrets.h")
#include "secrets.h"
#else
#include "secrets.example.h"
#endif

namespace {
constexpr uint32_t RECONNECT_MS = 10000;
constexpr uint32_t MAX_EVENT_AGE_MS = 5000;
struct Impact {
  float deviationG;
  uint32_t detectedMs;
  int64_t detectedEpochMs;
};
QueueHandle_t impacts = nullptr;

bool clockReady() {
  return time(nullptr) >= 1700000000; // Wait for SNTP before certificate validation.
}

// Called only on the network task. No POST retries: a lost response could still
// mean the server counted the event. Retrying could duplicate map incidents.
void sendImpact(const Impact &impact) {
  WiFiClientSecure client;
  client.setCACert(CLOUD_ROOT_CA);
  client.setHandshakeTimeout(5);
  HTTPClient http;
  http.setConnectTimeout(3000);
  http.setTimeout(3000);
  if (!http.begin(client, String(SERVER_URL) + "/api/hazards")) {
    Serial.println("CLOUD failed: invalid server URL; event discarded.");
    return;
  }
  http.addHeader("Content-Type", "application/json");
  const time_t seconds = impact.detectedEpochMs / 1000;
  struct tm utc;
  gmtime_r(&seconds, &utc);
  char date[24], detectedAt[32];
  strftime(date, sizeof date, "%Y-%m-%dT%H:%M:%S", &utc);
  snprintf(detectedAt, sizeof detectedAt, "%s.%03dZ", date, (int)(impact.detectedEpochMs % 1000));
  char body[160];
  snprintf(body, sizeof body,
           "{\"source\":\"ttgo\",\"impact\":%.3f,\"impact_unit\":\"g\",\"detected_at\":\"%s\"}",
           impact.deviationG, detectedAt);
  const int status = http.POST(body);
  if (status == 201) {
    Serial.printf("CLOUD accepted: %s\n", http.getString().c_str());
  } else if (status == 409) {
    Serial.printf("CLOUD rejected: %s\n", http.getString().c_str());
  } else if (status < 0) {
    Serial.printf("CLOUD upload uncertain: %s; check map count before another test. No retry.\n",
                  http.errorToString(status).c_str());
  } else {
    Serial.printf("CLOUD rejected HTTP %d: %s\n", status, http.getString().c_str());
  }
  http.end();
}

void checkCloud() {
  WiFiClientSecure client;
  client.setCACert(CLOUD_ROOT_CA);
  client.setHandshakeTimeout(5);
  HTTPClient http;
  http.setConnectTimeout(3000);
  http.setTimeout(3000);
  if (!http.begin(client, String(SERVER_URL) + "/api/state")) return;
  const int status = http.GET();
  if (status == 200) Serial.println("CLOUD reachable: HTTPS verified. Map location will be attached by server.");
  else Serial.printf("CLOUD check failed (%d): %s\n", status,
                     status < 0 ? http.errorToString(status).c_str() : http.getString().c_str());
  http.end();
}

void cloudTask(void *) {
  bool wasConnected = false;
  bool timeStarted = false;
  bool cloudChecked = false;
  uint32_t lastConnect = millis();
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.println("WIFI connecting to configured hotspot (2.4 GHz required).");
  for (;;) {
    const bool connected = WiFi.status() == WL_CONNECTED;
    if (connected != wasConnected) {
      Serial.println(connected ? "WIFI connected: " + WiFi.localIP().toString()
                               : String("WIFI disconnected; impacts will not be uploaded until reconnected."));
      wasConnected = connected;
      cloudChecked = false;
    }
    if (!connected && millis() - lastConnect >= RECONNECT_MS) {
      lastConnect = millis();
      Serial.println("WIFI retrying hotspot connection...");
      WiFi.reconnect();
    }
    if (connected && !timeStarted) {
      configTime(0, 0, "pool.ntp.org", "time.google.com");
      timeStarted = true;
      Serial.println("CLOUD waiting for network time to verify HTTPS...");
    }
    if (connected && clockReady() && !cloudChecked) {
      checkCloud();
      cloudChecked = true;
    }
    Impact impact;
    if (xQueueReceive(impacts, &impact, pdMS_TO_TICKS(100)) == pdTRUE) {
      if (!connected || !clockReady() || millis() - impact.detectedMs > MAX_EVENT_AGE_MS) {
        Serial.println("CLOUD skipped: connection/time unavailable or event expired. No replay.");
      } else {
        sendImpact(impact);
      }
    }
  }
}
} // namespace

void startCloudReporting() {
  if (!WIFI_SSID[0] || !WIFI_PASSWORD[0]) {
    Serial.println("CLOUD disabled: fill hotspot credentials in local secrets.h and re-upload.");
    return;
  }
  if (strncmp(SERVER_URL, "https://", 8) != 0) {
    Serial.println("CLOUD disabled: SERVER_URL must use HTTPS.");
    return;
  }
  impacts = xQueueCreate(4, sizeof(Impact));
  if (!impacts) {
    Serial.println("CLOUD disabled: could not allocate event queue.");
    return;
  }
  // Keep TLS/DNS/HTTP on the other core, separate from the 100 Hz sensor loop.
  if (xTaskCreatePinnedToCore(cloudTask, "cloudReporter", 12288, nullptr, 1, nullptr, 0) != pdPASS) {
    vQueueDelete(impacts);
    impacts = nullptr;
    Serial.println("CLOUD disabled: could not start network task.");
  }
}

void queueImpact(float deviationG, uint32_t detectedMs) {
  if (!impacts || WiFi.status() != WL_CONNECTED || !clockReady()) {
    Serial.println("CLOUD skipped: Wi-Fi/time not ready. Impact remains in serial only.");
    return;
  }
  // Capture UTC now, correcting for the few milliseconds since the sensor
  // trigger. Freeze it in the queue so upload latency or later SNTP corrections
  // cannot move the event timestamp. Unsigned subtraction handles millis wrap.
  struct timeval utc;
  gettimeofday(&utc, nullptr);
  const int64_t detectedEpochMs = int64_t(utc.tv_sec) * 1000 + utc.tv_usec / 1000
                                 - uint32_t(millis() - detectedMs);
  const Impact impact{deviationG, detectedMs, detectedEpochMs};
  if (xQueueSend(impacts, &impact, 0) != pdTRUE) {
    Serial.println("CLOUD skipped: upload queue full.");
  }
}
