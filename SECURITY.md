# Security and safety

## Physical safety

This code drives a real car. Before running anything that moves it:

- Lift the wheels for the first run of any new motion code, and send short pulses (≤ 0.3 s) first.
- Keep a hand near the power switch. The firmware stops on command timeout and on the ultrasonic sensor, but the camera has
  a blind zone of about 30 cm on each side.
- Unplug the WiFi camera's serial cable before uploading firmware (it shares the Uno's serial pins).

If you find a way the car keeps moving when it should stop (a stop command that is lost, a timeout that does not fire, an
arrival signal without a real arrival), please treat it as a security issue and report it as below.

## Reporting a vulnerability

Please **do not** open a public issue. Use
[GitHub private vulnerability reporting](https://github.com/wujiajunhahah/aurora-x-rescue-rover/security/advisories/new).
Include the commit, the firmware version and the steps to reproduce. We aim to reply within a week.

## Scope

The car's camera opens an unencrypted WiFi hotspot (`Yahboom_ESP32_WIFI`) and accepts control commands from anyone on it.
That is how the vendor hardware works and is out of scope; do not run the car on networks or in places where that matters.
The web console (`src/search_car/server.py`) is meant for a local network only and has no login.
