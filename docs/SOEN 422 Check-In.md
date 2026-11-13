**Setup and hardware**

- [x] ~~Set up the GitHub repo with `firmware/reporter-ttgo`, `firmware/rider-nano`, `server/`~~  
- [ ] Collect components from the lab: accelerometer, reed switch and magnet, servo, buzzer, RGB LED, push button, 18650 battery and holder  
- [ ] Decide on the “proximity sensors” in your checklist. They aren’t in your hardware list, so either add a specific sensor or drop them.

**Reporter node (TTGO)**

- [ ] Wire the accelerometer and confirm I2C readings  
- [ ] Write a pothole detection algorithm: Z-axis spike threshold, a cooldown so one pothole isn’t logged several times, and calibration  
- [ ] Add manual reporting with a debounced push button  
- [ ] Build mock GPS: a predefined route that advances over time or with wheel distance  
- [ ] Get Wi-Fi working through the phone hotspot, with auto-reconnect  
- [ ] Uplink: POST hazard reports as JSON  
- [ ] Downlink: fetch nearby hazards or danger zones periodically  
- [ ]  Relay hazard data and speed to the Nano over serial

**Cloud server**

- [ ] REST API: `POST /hazards` and `GET /hazards?lat=&lon=&radius=`  
- [ ] Database schema covering hazards, reports, and danger zones  
- [ ] Danger-zone logic: cluster N reports within X meters into one zone  
- [ ] Deploy to a public host  
- [ ] Web UI with a hazard map and live device status

**Rider node (Nano)**

- [ ] Design the wheel  
- [ ] Speed from the reed switch: interrupt, wheel circumference, debounce  
- [ ] Serial protocol to and from the TTGO, with a voltage divider on Nano TX → ESP32 RX (5V vs 3.3V)  
- [ ] Braking decision: distance to zone plus speed threshold triggers the servo  
- [ ] Servo control on a separate power rail, since a servo current spike can brown out the boards  
- [ ] LED and buzzer warning states (safe / caution / braking)

**Integration and deliverables**

- [ ] End-to-end test from report to cloud to fetch to brake  
- [ ] Bench demo rig: spin a wheel with the magnet, or move a magnet by hand past the reed switch  
- [ ] (Optional) Replace the wired serial with ESP-NOW or BLE  
- [ ] 5-min video and source code (Nov 30\)  
- [ ] 3 slides (Dec 1 noon). The design assessment slide must cover reliability, cost, safety, security, and ethics.  
- [ ] Final report with the AI Usage Disclosure section. Since you’re using Claude now, start keeping notes for it.

