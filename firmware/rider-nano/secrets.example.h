// Copy this file to secrets.h (same folder) and fill in your values.
// secrets.h is gitignored so Wi-Fi passwords never reach the repository.
#pragma once

#define WIFI_SSID "your-hotspot-name"
#define WIFI_PASSWORD "your-hotspot-password"

// No trailing slash. Live site, or your laptop's LAN address when running `make dev`
// (e.g. "http://192.168.1.42:5050"; the ESP32 must be on the same network).
#define SERVER_URL "https://roadwatchproject.pythonanywhere.com"
