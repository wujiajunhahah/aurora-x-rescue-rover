# AURORA X · Rescue Rover

**A low-cost car that finds a person through smoke-like blur, and stops right in front of them.**

English · [中文](README.zh-CN.md)

[![CI](https://github.com/wujiajunhahah/aurora-x-rescue-rover/actions/workflows/ci.yml/badge.svg)](https://github.com/wujiajunhahah/aurora-x-rescue-rover/actions/workflows/ci.yml)
[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](LICENSE)

![AURORA X showcase cover](docs/showcase/AURORA-X-Preview.jpg)

We taped a fixed blur film over the camera of a Yahboom Roboduino V2 mecanum car to stand in for smoke and dust.
A laptop sharpens the blurred video with OpenCV, finds a mannequin with a fine-tuned YOLO26n, and drives the car over WiFi
in small, checked steps: **search → align → approach → stop**. Group 06, HKUST, Nov–Dec 2026.

| See it | Link |
|---|---|
| Final presentation (English, 3D replays, footage) | **https://search-car-showcase.vercel.app** · offline copy in [`docs/showcase/`](docs/showcase/README.md) |
| Every attempt and failure, day by day (Chinese) | https://search-car-demo.vercel.app/history/ · source [`docs/history/index.html`](docs/history/index.html) |
| 3D replay of the real search code in the simulator | https://search-car-demo.vercel.app/demo.html |

## Results

Measured numbers only. Each one names its conditions; sources are in [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md)
and the [decision log](docs/DECISIONS.md).

| Result | Conditions |
|---|---|
| **4 / 4** stationary searches found the mannequin and arrived | Real car, blur film on, `mannequin-v6`, Dec 2 (11.9 / 22.5 / 34.3 / 18.9 s) |
| **6 / 6** arrivals without a collision | Real car, Dec 2, after the one-big-lunge fix (D-047); stop distance about 5–10 cm by eye |
| **20 / 20** simulated offices solved | 3 × 3 m area with a boundary; sonar alone got stuck in 16 of 20 (`tools/nav_eval.py`) |
| **1.00** median actual ÷ commanded turn | 20 small "turn 15°" steps on the real car (D-050); before calibration a 90° turn came out at about 102° |
| **40 / 40** frames detected after enhancement, **0 / 195** before | Vision clip 114 and five blurred clips, YOLO26n, conf 0.25 ([experiments](docs/VISION_EXPERIMENTS.md)) |
| **73 / 86** held-out images detected by the demo weights | `mannequin-v6`, IoU ≥ 0.50, conf 0.25; round 3 got 78 / 86 but with 4× more stray boxes (D-049) |

Not done: with the demo weights, walking search (stage 2) found the mannequin 0 / 3 times on the real car on Dec 2; it
locked onto a strip of sunlight on a door instead. Obstacle search (stage 3) has only run in the simulator. See [what is still open](docs/PROJECT_STATUS.md#3-未验证--未解决).

## How it works

```
 camera (320×240, ~6.6 fps, through blur film)
   │ WiFi MJPEG
   ▼
 laptop ── enhance (local contrast normalise + letterbox) ── YOLO26n fine-tuned ── confirm over frames
   │                                                                                   │
   │  roam.py: where to look next (expanding square in 3 × 3 m)     patrol/: scan → align (≤15° per step,
   │                                                                 check a new frame) → approach → arrive
   ▼ WebSocket "$n,0,0,0#"
 Uno firmware: timed pulses, stop on timeout, ultrasonic stop, obstacle cruise, lights and sound
```

The laptop decides; **the car keeps itself safe**. The firmware times every pulse and stops on its own when commands stop
arriving or something is too close, and the laptop cannot override that. The car sends no sensor data back over WiFi, so
the laptop only knows it moved by watching the picture. Details: [ARCHITECTURE](docs/ARCHITECTURE.md) ·
[HARDWARE_PROTOCOL](docs/HARDWARE_PROTOCOL.md) · [PATROL](docs/PATROL.md) · [SIGNALS](docs/SIGNALS.md).

## Try it without a car (5 minutes)

macOS or Linux, Python 3.10+.

```bash
git clone https://github.com/wujiajunhahah/aurora-x-rescue-rover.git
cd aurora-x-rescue-rover
./scripts/setup.sh                  # .venv + dependencies
./scripts/get_assets.sh             # demo weights from the release, sha256-checked (~27 MB)
.venv/bin/pytest -q                 # 180 tests, no hardware
./scripts/run_console.sh --mock --target mannequin-v6
```

Open the address it prints. The simulator stands in for the car and camera (with a mannequin and optional obstacles); use
the joystick, or the **Find the mannequin** panel to run the same three-stage search the real car runs. From the terminal:

```bash
.venv/bin/python tools/find.py --mock --yes --stage 1   # 1 search in place · 2 search on the move · 3 around obstacles
.venv/bin/python tools/nav_eval.py                      # 20 random simulated offices
```

## Reproduce on the real car

1. **Hardware.** Yahboom Roboduino V2 mecanum kit (Arduino Uno + ESP32 WiFi camera on a pan servo, ultrasonic sensor,
   RGB lights, buzzer). Put a fixed blur film over the lens. Vendor manuals: [VENDOR_RESOURCES](docs/VENDOR_RESOURCES.md).
2. **Firmware.** `brew install arduino-cli`, then `./scripts/build_firmware.sh`. **Unplug the camera's serial cable before
   uploading.** [SETUP](docs/SETUP.md)
3. **Network.** Join the car's hotspot `Yahboom_ESP32_WIFI` and turn off auto-join for your usual WiFi;
   `route -n get 192.168.4.1` must show `en0`.
4. **Check.** `.venv/bin/python tools/ready_check.py --car` (network, camera, serial, weights).
5. **Run.** Lift the wheels the first time. Then `.venv/bin/python tools/find.py --stage 1 --calibrate`.
   Every run records video and adds a line to `captures/experiments/LOG.md`.
6. **Review.** `.venv/bin/python tools/replay.py all` lines up video and logs into key-frame sheets and timelines.

One-page field checklist: [FIELD_CHECKLIST](docs/FIELD_CHECKLIST.md). Operator manual: [OPERATION](docs/OPERATION.md).

## Reproduce the vision results

```bash
./scripts/get_assets.sh data                  # v6 training set + the vision team's 86 held-out test images
.venv/bin/python tools/train_target.py --name mannequin-v6 --imgsz 320 --batch 8   # retrains models/mannequin-v6.pt
```

The exact data and settings of each round are in [DATA.md](docs/DATA.md). Every new weight is checked on the same 86 held-out images (IoU ≥ 0.50, conf 0.25 and 0.45) before it goes on the car.
Testing only on our own home footage once hid a regression from 78 to 21 (D-049). Reports with metrics:
[round 3](docs/reports/mannequin-v3-20261130/README.md) · [round 4](docs/reports/mannequin-cv-v4-20261202/README.md) ·
[enhancement experiments](docs/VISION_EXPERIMENTS.md) · [data layout](docs/DATA.md). All files: [docs/ASSETS.md](docs/ASSETS.md).

## How we got here

Five weeks, 117 commits, 59 written decisions, 194 logged real-car runs. The short version:

| Version | Idea | What the real car taught us |
|---|---|---|
| v1 · Nov 19 | Sweep the camera, then turn the body 0.7 × the angle | Found the target, lost it while turning |
| v2 · Nov 23 | Align from the picture only | Still overshot: the car turned about 3× faster than assumed |
| v3 · Nov 26 am | Turn model + visual compass + focus-of-expansion | Fine in simulation; on the car, 7 lost alignments |
| v4 · Nov 26 pm | Centre the camera, ≤15° per step, check every step | 3 / 3 arrivals at a bottle |
| Dec 1–2 | One command, three stages (`tools/find.py`); replay tool; mannequin weights v4 → v6 | 4 / 4 stationary arrivals, 6 / 6 without collision |

Failures we kept on record: colour-based floor detection (white cabinets looked like floor), COCO "person" not seeing the
mannequin at home but seeing a ladder, a 0.28-confidence box that made the car lunge past the target, and home-only testing
that hid a weaker model. The full story, with photos and videos, is the [history page](https://search-car-demo.vercel.app/history/);
the reasoning behind each change is in [DECISIONS.md](docs/DECISIONS.md) (D-001 … D-059).

## Repository map

```
src/search_car/        laptop side: camera, enhance, vision, patrol/, roam, nav/, server, mock simulator, replay
firmware/              Uno firmware (v4)          web/        phone / laptop console
config/                camera, patrol, targets    tools/      find, replay, calibration, training, evaluation
tests/                 180 tests, no hardware     scripts/    setup, console, firmware build, asset download
docs/                  status, architecture, protocol, decisions, reports, history page, showcase, 3D viewer
arduino-libs/          pinned open-source Arduino libraries        models/yolo26n.pt   pretrained weights
```

Most docs are in Chinese; the showcase and this README are in English. Start with
[GETTING_STARTED](docs/GETTING_STARTED.md). AI coding agents read [AGENTS.md](AGENTS.md).

## Team

| Member | Role |
|---|---|
| <a href="https://github.com/wujiajunhahah"><img src="https://github.com/wujiajunhahah.png?size=96" width="48" height="48" alt="@wujiajunhahah"></a><br>**Wu Jiajun**<br>[@wujiajunhahah](https://github.com/wujiajunhahah) | Hardware and motion control: firmware, search, navigation, console |
| <a href="https://github.com/GimmyBoy0328"><img src="https://github.com/GimmyBoy0328.png?size=96" width="48" height="48" alt="@GimmyBoy0328"></a><br>**Guo Zhenxuan**<br>[@GimmyBoy0328](https://github.com/GimmyBoy0328) | Computer vision: enhancement, detection, training, evaluation |
| <a href="https://github.com/chen0621wen"><img src="https://github.com/chen0621wen.png?size=96" width="48" height="48" alt="@chen0621wen"></a><br>**Chen Wenjie**<br>[@chen0621wen](https://github.com/chen0621wen) | Data and annotation, slide content |
| <a href="https://github.com/yuej16806-beep"><img src="https://github.com/yuej16806-beep.png?size=96" width="48" height="48" alt="@yuej16806-beep"></a><br>**Jiang Yue**<br>[@yuej16806-beep](https://github.com/yuej16806-beep) | Demo, video and presentation |

## Contributing, license, citation

Issues, questions and pull requests are welcome: see [CONTRIBUTING](CONTRIBUTING.md), the
[Code of Conduct](CODE_OF_CONDUCT.md), and [SECURITY](SECURITY.md) (this code moves a real car).
Questions go to [Discussions](https://github.com/wujiajunhahah/aurora-x-rescue-rover/discussions).

Licensed under the [GNU AGPL-3.0](LICENSE). Third-party parts keep their own licenses: [NOTICE](NOTICE.md).
If this helps your work, please cite it ([CITATION.cff](CITATION.cff)), and a ⭐ helps others find it.
