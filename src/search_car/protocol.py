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


def encode_motion(motion: Motion, ms: int = 0, speed: int = 0) -> str:
    """运动指令 ``$<编号>,<毫秒>,<速度>,0#``。

    - ms=0：持续运动直到下一条指令（官方固件和手机 APP 的行为）。
    - ms>0：由本项目固件 v2 计时，到点自己停车；官方固件会忽略这个字段（电脑端仍会补发停车）。
    - speed=0：用固件默认速度（75/255）；官方固件忽略。
    """
    if not 0 <= ms <= 1000:
        raise ValueError(f"pulse ms out of range: {ms}")
    if not 0 <= speed <= 255:
        raise ValueError(f"speed out of range: {speed}")
    return f"${int(Motion(motion))},{int(ms)},{int(speed)},0#"


def encode_watchdog(ms: int) -> str:
    """固件 v2：超过 ms 毫秒没收到任何指令就停车（0 关闭）。官方固件忽略。"""
    if not 0 <= ms <= 5000:
        raise ValueError(f"watchdog ms out of range: {ms}")
    return f"$W{int(ms)}#"


def encode_estop_distance(cm: int) -> str:
    """固件 v2：前进时超声波读数小于 cm 厘米就急停（0 关闭）。官方固件忽略。"""
    if not 0 <= cm <= 200:
        raise ValueError(f"emergency distance out of range: {cm}")
    return f"$U{int(cm)}#"


class Light(IntEnum):
    """固件 v2 的板载声光灯语（RGB + Logo 灯 + 蜂鸣器），见 docs/SIGNALS.md。"""

    OFF = 0
    SEARCH = 1  # 蓝色慢呼吸：正在巡检
    FOUND = 2  # 黄灯快闪 + 两声短鸣：发现目标
    APPROACH = 3  # 青色常亮、Logo 闪：正在靠近
    ARRIVED = 4  # 红蓝交替 + 两音警笛 3.2 s，然后绿灯：已到达
    STOPPED = 5  # 琥珀色慢闪 + 一声低音：保护停车（不是到达）


def encode_light(pattern: Light) -> str:
    return f"$L{int(Light(pattern))}#"


def encode_sound(on: bool, volume: int = 1) -> str:
    """$S0# 静音（灯照常）；$S<1~10># 开声音并设音量（固件 v3：1 最小，10 = 原来的满音量）。"""
    return f"$S{max(1, min(10, int(volume))) if on else 0}#"


def encode_arrival(cm: int) -> str:
    """靠近阶段开启到达闸门：前进时超声波小于 cm 就停车并播放「到达」；0 关闭并解锁前进。"""
    if not 0 <= cm <= 200:
        raise ValueError(f"arrival distance out of range: {cm}")
    return f"$A{int(cm)}#"


def encode_servo(angle: int) -> str:
    """摄像头舵机 B 通道，格式 ``$B<三位角度>#``。固件会把有效范围限制在 35~145 度。"""
    if not 0 <= angle <= 180:
        raise ValueError(f"servo angle out of range: {angle}")
    return f"$B{angle:03d}#"


def encode_cruise(speed: int) -> str:
    """固件 v3：避障巡航（方案 D）。重发同一条 = 心跳；0 = 停。任何运动指令也会退出巡航。"""
    if not 0 <= speed <= 255:
        raise ValueError(f"cruise speed out of range: {speed}")
    return f"$M{int(speed)}#"


def encode_avoid_now() -> str:
    """固件 v3：巡航中马上按「前方有障碍」处理（电脑发现画面不动 = 顶在超声波没听到的东西上）。"""
    return "$N#"


def encode_wall(delta: int) -> str:
    """固件 v3：虚拟墙灵敏度：车底红外读数和起点地面相差超过它 = 压到胶带（0 关闭）。"""
    if not 0 <= delta <= 1023:
        raise ValueError(f"wall delta out of range: {delta}")
    return f"$V{int(delta)}#"


def encode_report(ms: int) -> str:
    """固件 v3：每 ms 毫秒从串口打印一行传感器读数（0 关闭；拔掉摄像头线时经 USB 看）。"""
    if not 0 <= ms <= 5000:
        raise ValueError(f"report ms out of range: {ms}")
    return f"$T{int(ms)}#"


def encode_ir(enabled: bool) -> str:
    """固件 v4：WiFi 模式里的红外遥控开关。$K1# 打开（开机默认），$K0# 关（急停 / 自动任务中）。"""
    return f"$K{1 if enabled else 0}#"
