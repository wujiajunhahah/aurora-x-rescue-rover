"""车辆链路与运动控制器。

- ``WsLink``：向摄像头的 WebSocket 控制通道发送一条文本指令（和官方 APP 一样，每条新建连接）。
- ``MotionController``：把「持续按住 / 脉冲 / 急停」翻译成指令，并提供**电脑端的自动停车保护**：
  超过 ``ttl`` 没有收到新的「按住」心跳就发停车。官方固件没有超时停车，在固件加上之前由它兜底。
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Protocol
from urllib.parse import urlparse

from .protocol import CONTROL_URL, Motion, encode_cruise, encode_ir, encode_motion, encode_servo

SERVO_MIN, SERVO_MAX, SERVO_CENTER = 35, 145, 90  # 与固件限位一致，避免摄像头撞到拓展板
MAX_PULSE_MS = 1000
# 电脑补发停车的时刻 = 脉冲真正发出后 ms + 余量。
# 固件自己按时长停，补发只是兜底，不能把固件的脉冲截短
PULSE_MARGIN_S = 0.05


class Link(Protocol):
    def send(self, text: str) -> bool: ...


class WsLink:
    """每条指令新建一次 WebSocket 连接，发送后关闭。"""

    def __init__(self, url: str = CONTROL_URL, timeout: float = 1.0):
        self.url = url
        self.timeout = timeout
        self.host = urlparse(url).hostname or ""
        self.ok: bool | None = None
        self.latency_ms: float | None = None
        self.last_error = ""
        self.sent = 0

    def send(self, text: str) -> bool:
        import websocket

        t0 = time.monotonic()
        try:
            # 必须绕过环境变量里的代理（HTTP_PROXY 等）：摄像头在本地热点里，代理访问不到
            ws = websocket.create_connection(
                self.url, timeout=self.timeout, http_no_proxy=[self.host]
            )
            try:
                ws.send(text)
            finally:
                ws.close()
        except (OSError, websocket.WebSocketException) as exc:
            self.ok, self.last_error = False, f"{type(exc).__name__}: {exc}"
            return False
        self.ok, self.last_error = True, ""
        self.latency_ms = (time.monotonic() - t0) * 1000
        self.sent += 1
        return True


class MotionController:
    """线程安全的运动状态：期望动作 → 实际发出的动作，带心跳超时与急停锁存。"""

    STOP_REPEATS = 3
    CONFIG_EVERY_S = 5.0
    IR_EVERY_S = 2.0
    # 舵机指令没送到就下一轮重发同一个角度（重发没有副作用），最多 2 次；
    # 运动脉冲不重发（可能其实送到了，只是关连接时报错）。
    # 2026-12-02 真车：一条 $B090# 没送到，舵机停在 127°，巡检却把 90° 那个方向记成看过了
    SERVO_RETRIES = 2

    def __init__(
        self,
        link: Link,
        ttl: float = 0.4,
        keepalive: float = 0.25,
        firmware_config: tuple[str, ...] = (),
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        """keepalive：持续运动时每隔多久重发一次当前指令，喂固件 v2 的超时看门狗。
        firmware_config：启动时及每 5 s 重发的固件配置（看门狗、急停距离），Uno 重启后也能恢复。
        """
        self.link, self.ttl, self.clock, self.sleep = link, ttl, clock, sleep
        self.keepalive, self.firmware_config = keepalive, tuple(firmware_config)
        self._last_motion_send = 0.0
        self._last_config = -1e9
        self.config_ok: bool | None = None  # 看门狗/急停/静音最近一次是否送达
        self._pulse_ms = 0
        self._lock = threading.RLock()  # 只保护状态，绝不在持有它时做网络 I/O
        self._io = threading.Lock()  # 串行化发送（每条指令新建 WiFi 连接，最长 1 s）
        self._pulse_seq = 0  # 每个新脉冲加 1，用来判断发送期间有没有被新脉冲覆盖
        self._want = Motion.STOP
        self._sent: Motion | None = None
        self._deadline = 0.0
        self._pulse = False
        self.estopped = False
        self.servo_angle = SERVO_CENTER
        self._servo_sent: int | None = SERVO_CENTER  # 固件开机默认回到 90 度
        self._servo_fails = 0  # 当前这个角度连续没送到几次
        self.cruise_speed = 0  # 固件 v3 避障巡航（>0 = 巡航中，每 keepalive 发一次心跳）
        self._last_cruise = -1e9
        # 固件 v4 红外遥控开关（$K）：按急停 / 自动任务决定；变了马上发，平时每 IR_EVERY_S 重发。
        # None = 不管（旧工具、单元测试）；控制台会设成 True / False
        self.ir_enabled: bool | None = None
        self._ir_sent: bool | None = None
        self._last_ir = -1e9
        self.last_cmd = ""
        self.last_cmd_at = 0.0
        self.log: list[tuple[float, str]] = []
        self.on_note: Callable[[str], None] | None = None  # 每条日志的回调（写运行记录）
        self.fail_streak = 0  # 连续发送失败的次数（WiFi 断了会一直涨）
        self._stop_thread = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- 对外接口 ----
    def hold(self, motion: Motion) -> bool:
        """持续动作：客户端按住时每 ~150 ms 调用一次；超过 ttl 没有刷新就自动停车。"""
        with self._lock:
            if self.estopped:
                return False
            motion = Motion(motion)
            if motion == Motion.STOP:
                return self.release()
            self.cruise_speed = 0  # 运动指令会让固件退出巡航
            if self._pulse and self._want != Motion.STOP and self.clock() < self._deadline:
                return True  # 脉冲进行中，不被心跳改写
            self._want, self._pulse = motion, False
            self._deadline = self.clock() + self.ttl
            return True

    def release(self) -> bool:
        with self._lock:
            if self.cruise_speed:
                self.cruise_speed, self._sent = 0, None  # 巡航中：要真的发一次停车
            self._want, self._pulse = Motion.STOP, False
            return True

    def cruise(self, speed: int) -> bool:
        """固件 v3 避障巡航：固件自己直走、避障、躲胶带；这里只按 keepalive 发心跳。"""
        with self._lock:
            if self.estopped:
                return False
            self._want, self._pulse = Motion.STOP, False
            self._sent = Motion.STOP
            self.cruise_speed, self._last_cruise = max(1, min(int(speed), 255)), -1e9
            return True

    def pulse(self, motion: Motion, ms: int) -> bool:
        """脉冲：动 ms 毫秒后自动停车，用于「小步转动、停、看一帧」。"""
        with self._lock:
            if self.estopped:
                return False
            ms = max(30, min(int(ms), MAX_PULSE_MS))
            self.cruise_speed = 0
            self._want, self._pulse, self._pulse_ms = Motion(motion), True, ms
            self._sent = None  # 即使和上一个动作相同，也要发出新的脉冲
            self._pulse_seq += 1
            self._deadline = self.clock() + ms / 1000
            return True

    @property
    def busy(self) -> bool:
        """是否有动作正在执行（脉冲或按住）。"""
        with self._lock:
            return self._want != Motion.STOP

    def estop(self) -> None:
        """急停：立即停车并锁存，必须 reset() 才能再动。"""
        with self._lock:
            self.estopped = True
            self.cruise_speed = 0
            lock_ir = self.ir_enabled is not None
            if lock_ir:  # 急停锁住遥控器：先锁再停车，免得按着的遥控器又把车开起来
                self.ir_enabled, self._ir_sent, self._last_ir = False, False, self.clock()
            self._want, self._pulse = Motion.STOP, False
        if lock_ir:
            with self._io:
                ir_ok = self._send(encode_ir(False))
            if not ir_ok:
                with self._lock:
                    self._ir_sent = None  # 没送到：控制线程下一轮重发
        self._send_stop()

    def reset(self) -> None:
        with self._lock:
            self.estopped = False

    def command(self, text: str) -> bool:
        """立即发送一条非运动指令（灯语、到达闸门、声音开关）；返回是否送到。"""
        with self._io:
            return self._send(text)

    def set_servo(self, angle: int) -> int:
        with self._lock:
            self.servo_angle = max(SERVO_MIN, min(int(angle), SERVO_MAX))
            return self.servo_angle

    # ---- 周期执行 ----
    def step(self) -> None:
        """由后台线程每 ~30 ms 调用；测试里可手动调用。

        先在状态锁里决定这一轮要发什么，再放开状态锁去发：网络卡住时（每条最长 1 s），
        网页刷新、巡检查询 busy、急停都不会被堵住。
        """
        plan: list[tuple[str, str]] = []  # (指令, 类别)
        with self._lock:
            now = self.clock()
            due = now - self._last_config >= self.CONFIG_EVERY_S
            if self.firmware_config and due and not self._pulse:  # 脉冲期间不插队，免得脉冲晚发
                self._last_config = now
                plan += [(text, "config") for text in self.firmware_config]
            if self._want != Motion.STOP and now >= self._deadline:
                self._want, self._pulse = Motion.STOP, False  # 心跳超时或脉冲结束
            seq = self._pulse_seq
            if self._want != self._sent:
                if self._want == Motion.STOP:
                    plan.append(("", "stop"))
                else:
                    ms = self._pulse_ms if self._pulse else 0  # 脉冲交给固件计时
                    plan.append(
                        (encode_motion(self._want, ms=ms), "pulse" if self._pulse else "move")
                    )
                    self._last_motion_send = now
                self._sent = self._want
            elif self._want != Motion.STOP and not self._pulse:
                if now - self._last_motion_send >= self.keepalive:  # 持续运动：喂固件看门狗
                    plan.append((encode_motion(self._want), "move"))
                    self._last_motion_send = now
            if self.cruise_speed and now - self._last_cruise >= self.keepalive:
                plan.append((encode_cruise(self.cruise_speed), "cruise"))
                self._last_cruise = now
            ir_due = self.ir_enabled != self._ir_sent or now - self._last_ir >= self.IR_EVERY_S
            if self.ir_enabled is not None and ir_due:
                self._ir_sent, self._last_ir = self.ir_enabled, now
                plan.append((encode_ir(self.ir_enabled), "ir"))
            if self.servo_angle != self._servo_sent:
                self._servo_sent = self.servo_angle
                plan.append((encode_servo(self.servo_angle), "servo"))
        config_ok = []
        for text, kind in plan:
            if kind == "stop":
                self._send_stop()
                continue
            with self._io:
                ok = self._send(text)
            if kind == "config":
                config_ok.append(ok)
            elif kind == "servo":
                with self._lock:
                    if ok or self._servo_fails >= self.SERVO_RETRIES:
                        self._servo_fails = 0
                    else:
                        self._servo_fails += 1
                        self._servo_sent = None  # 下一轮重发
            elif kind == "ir" and not ok:
                with self._lock:
                    self._ir_sent = None  # 没送到：下一轮重发
            elif kind == "pulse":
                with self._lock:  # 从实际发出时刻重新计时（发送可能排队、走 WiFi 要 100+ ms）
                    if self._pulse_seq == seq and self._pulse:
                        self._deadline = self.clock() + self._pulse_ms / 1000 + PULSE_MARGIN_S
        if config_ok:
            self.config_ok = all(config_ok)

    def start(self) -> None:
        self._send_stop()
        self._thread = threading.Thread(target=self._run, name="motion-controller", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop_thread.set()
        if self._thread:
            self._thread.join(timeout=1)
        self._send_stop()

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "want": Motion(self._want).name,
                "pulse": self._pulse,
                "sent": Motion(self._sent).name if self._sent else None,
                "estopped": self.estopped,
                "cruise": self.cruise_speed,
                "servo_angle": self.servo_angle,
                "ir": self.ir_enabled,
                "last_cmd": self.last_cmd,
                "last_cmd_age": (
                    round(self.clock() - self.last_cmd_at, 2) if self.last_cmd_at else None
                ),
            }

    # ---- 内部 ----
    def _run(self) -> None:
        while not self._stop_thread.wait(0.03):
            try:
                self.step()
            except Exception as exc:  # noqa: BLE001  后台线程不能因为一次异常退出，否则小车失去停车保护
                self._note(f"controller error: {exc}")

    def _send_stop(self) -> None:
        with self._io:
            for i in range(self.STOP_REPEATS):  # 停车指令重复发，防止单次丢包
                self._send(encode_motion(Motion.STOP))
                if i < self.STOP_REPEATS - 1:
                    self.sleep(0.04)
        with self._lock:
            if self._want == Motion.STOP:
                self._sent = Motion.STOP

    def _send(self, text: str) -> bool:
        ok = self.link.send(text)
        self.last_cmd, self.last_cmd_at = text, self.clock()
        self.fail_streak = 0 if ok else self.fail_streak + 1
        self._note(f"{text} {'ok' if ok else 'FAILED'}")
        return ok

    def _note(self, msg: str) -> None:
        self.log.append((time.time(), msg))
        del self.log[:-400]
        if self.on_note:
            self.on_note(msg)
