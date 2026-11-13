# SOEN 422 Project Proposal

- Justin Mendoza, #40226540
- Gayane Petrosyan, #40311469

## Problem

Montreal is known to be one of the best micromobility cities in the world. With the Bixis in place and the 740 kilometres of bike lanes, it makes it really easy for people to use micromobilities for transport. However, Montreal is also known to have a lot of unmaintained pavement, specifically potholes and sharp bumps. Hitting a pothole unexpectedly on a lightweight vehicle and at a high speed often causes loss of control, severe falls, and injuries. Currently, municipal infrastructure reporting relies on manual citizen complaints, leaving active riders vulnerable to hazardous road conditions. Because lightweight vehicles don’t have the suspensions the cars do, even a minor pavement defect can trigger a severe accident, highlighting an urgent need for real-time hazard detection and automated rider protection.

## Proposed Solution

We will build a crowdsourced IoT network designed to make city riding safer by tracking road hazards and automatically slowing down bikes before they hit them. The system works through two main setups that will talk to each other:

**The Reporter Node:** This will be mounted on a test bike, and use an accelerometer to automatically catch sharp vertical jolts whenever you ride over a bad pothole or bump. It sends those GPS coordinates over Wi-Fi up to a cloud server (mock GPS for the demo), saving them and finding areas with a high density of potholes, and outlining them as danger areas. If a rider spots a hazard before hitting it, they can also log it manually with a simple push button.

**The Braking/Rider Node:** This goes onto a bike or scooter to keep an eye out in real-time. It constantly checks the cloud database for reported potholes along the route. The system will check the speed of the user and if they’re moving at a dangerous speed, it will start breaking for the user and slow them down to a safe speed before they get into the danger zone.

## Design Compliance Checklist

- **Inputs/Outputs:** Uses motion sensors (accelerometer), speed sensors (reed switch), proximity sensors, a servo motor (brake actuator), and an RGB LED / piezo buzzer (output).
- **Microcontroller:** Built around the TTGO ESP32 microcontroller (leveraging its built-in Wi-Fi and processing power) and supplemented by an Arduino Nano.
- **Internet Connectivity:** Connects to the Internet via onboard Wi-Fi using the TTGO ESP32 with connection to a mobile hotspot.
- **Distributed Logic:** Logic is distributed between the local embedded device (real-time speed tracking, local braking, and sensor reading) and a cloud platform (central database hosting map coordinates and hazard logs).
- **Bidirectional Messaging:** Messages travel in both directions—uplink (sending new pothole coordinates from the reporter node to the cloud) and downlink (fetching active pothole coordinates from the cloud database to the rider's braking node).
- **User Interface:** Features a local RGB LED and Piezo Buzzer warning system, paired with a web interface displaying real-time system status and downloaded hazard proximity.
- **Local Wireless Communication:** Uses local wireless protocol to enable direct node-to-node communication between local reporting sensors and the main control unit. We may also connect the two nodes by wired serial connection, depending on how reliable the wireless connection is.

## Initial Design of the System

### Hardware: Preliminary List of Required Hardware

- **Microcontrollers:** 1x TTGO ESP32 (Wi-Fi enabled), 1x Arduino Nano.
- **Sensors:**
  - Magnetometer & Accelerometer module (for pothole/bump impact detection).
  - Magnetic door sensor reed switch (for wheel rotation and speed calculation).
- **Actuators:** 1x Servo Motor (for mechanical brake pulling/actuation).
- **User Interface & Output:** 1x Piezo Buzzer, 1x RGB LED (or LED pack), Push Button.
- **Communication & Power:** Onboard Wi-Fi (TTGO ESP32), local wireless module, 1x Li-ion Battery 18650 with holder/charger, Dupont jumper wires, and breadboards.

### Mermaid Diagram

```mermaid
flowchart TD
    subgraph reporter["Reporter Node"]
        gps["Simulated GPS Coordinates"] --> esp["TTGO ESP32"]
        accelerometer["Accelerometer"] --> esp
        button["Push Button"] --> esp
    end

    subgraph rider["Rider Node"]
        reed["Reed Switch"] --> nano["Arduino Nano"]
        nano --> hazard{"Nearby Hazard and High Speed?"}
        hazard -->|No| normal["Normal Operation"]
        hazard -->|Yes| warning["LED + Buzzer"]
        hazard -->|Yes| servo["Servo: Simulated Braking"]
    end

    subgraph cloud["Cloud Server"]
        api["REST API"] <--> database[("Hazard Database")]
        api <--> proximity["Hazard Proximity Logic"]
    end

    esp <-->|Wi-Fi| hotspot["Phone Wi-Fi Hotspot"]
    esp <-->|Wired Serial: Hazard Alerts and Speed Data| nano
    hotspot <-->|Internet: Hazard Reports and Queries| api
```
