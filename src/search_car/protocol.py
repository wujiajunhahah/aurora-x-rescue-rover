"""Yahboom Roboduino V2 WiFi 摄像头控制通道的指令编码。

指令来自官方 YahboomCam APP 的前端代码，并与官方固件
(firmware/car_wifi_control/car_wifi_control.ino) 的运动枚举逐条对照过。
本模块只做编码，不做网络发送，便于单元测试。
"""

from enum import IntEnum

CAMERA_IP = "192.168.4.1"  # 摄像头自带热点 Yahboom_ESP32_WIFI 的固定地址
STREAM_URL = f"http://{CAMERA_IP}:81/stream"  # MJPEG 视频流
CONTROL_URL = f"ws://{CAMERA_IP}:2080/ws"  # WebSocket 控制通道，内容透传到 Uno 串口


class Motion(IntEnum):
    """固件 OmniDirectionalCar 枚举的子集；7 在固件中落入 default 分支，效果为停车。"""

    FORWARD = 1
    BACKWARD = 2
    STRAFE_LEFT = 3
    STRAFE_RIGHT = 4
    ROTATE_LEFT = 5
    ROTATE_RIGHT = 6
    STOP = 7


def encode_motion(motion: Motion) -> str:
    """运动指令，格式 ``$<编号>,0,0,0#``。固件速度固定，由固件的 iCarSpeed 决定。"""
    return f"${int(Motion(motion))},0,0,0#"


def encode_servo(angle: int) -> str:
    """摄像头舵机 B 通道，格式 ``$B<三位角度>#``。固件会把有效范围限制在 35~145 度。"""
    if not 0 <= angle <= 180:
        raise ValueError(f"servo angle out of range: {angle}")
    return f"$B{angle:03d}#"
