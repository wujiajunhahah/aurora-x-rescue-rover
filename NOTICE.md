# Notice: third-party code and assets

The project's own code, documents and media are released under the [GNU AGPL-3.0](LICENSE).
The parts below come from other people and keep their own licenses.

| Path | What it is | License |
|---|---|---|
| `models/yolo26n.pt` | YOLO26n pretrained weights from [Ultralytics](https://github.com/ultralytics/ultralytics). The `mannequin-*` weights in the Releases are fine-tuned from it. | AGPL-3.0 |
| `arduino-libs/IRremote/` | IRremote 4.3.1 | MIT ([LICENSE](arduino-libs/IRremote/LICENSE)) |
| `arduino-libs/Adafruit_NeoPixel/` | Adafruit NeoPixel 1.12.2 | LGPL-3.0 ([COPYING](arduino-libs/Adafruit_NeoPixel/COPYING)) |
| `arduino-libs/Adafruit_BusIO/` | Adafruit BusIO 1.16.0 | MIT ([LICENSE](arduino-libs/Adafruit_BusIO/LICENSE)) |
| `arduino-libs/Adafruit_PWM_Servo_Driver_Library/` | Adafruit PWM Servo Driver 3.0.2 | BSD ([license.txt](arduino-libs/Adafruit_PWM_Servo_Driver_Library/license.txt)) |
| `docs/viewer/vendor/three/` | three.js 0.187 | MIT ([LICENSE](docs/viewer/vendor/three/LICENSE)) |

## Yahboom Roboduino V2

The car is the Yahboom Roboduino V2 mecanum kit. Yahboom's manuals, courses, example code, drivers, app and assembly
video are **not** in this repository. Get them from Yahboom; see [docs/VENDOR_RESOURCES.md](docs/VENDOR_RESOURCES.md).

- `firmware/car_wifi_control/` started from Yahboom's `Multi_Functional_Control_Car` example. It has since been almost fully
  rewritten by this team: pulse timing, timeout stop, ultrasonic stop, obstacle cruise, virtual wall, volume and IR teleop.
- `docs/HARDWARE_PROTOCOL.md` describes the video stream and control commands. Yahboom does not document the PC-side
  interface, so we read it from the YahboomCam app's front-end code (method in section 7 of that document).
- `docs/viewer/car.glb` and the spinning car in the showcase were re-meshed from Yahboom's published STEP model, and are
  used here only to show the hardware.

"Yahboom" and "Roboduino" are Yahboom's names. This project is a student course project and is not affiliated with Yahboom
or Ultralytics.
