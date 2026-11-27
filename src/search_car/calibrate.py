"""开车前自动标定：只用摄像头，测出巡检需要的几何参数。

三步（每次运行控制台第一次点 Start 时自动做，约 15 秒）：
1. 舵机：舵机转 ±6°，看画面平移多少像素 → 视场角 hfov_deg、舵机方向 pan_sign
2. 车头方向（默认不做，run(heading=True) 才做）：前进再退回，用扩展焦点找车真正前进的方向
   → servo_center。麦轮前进会偏航，真车上不可靠，舵机中心请在控制台手动 Set center
3. 原地转动：左右交替小转 6 下，看画面平移 → 转速 rotate_deg_per_s、转向方向 rotate_sign
任何一步发现「指令发了画面却不变」都会报 CarNotMoving（轮子架空、没电、指令没送到），不能开始巡检。
图像测量见 egomotion.py。对着有纹理、1~3 m 外的场景最准。
"""

from __future__ import annotations

import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from .camera import FrameHub
from .egomotion import focus_of_expansion, image_change, image_shift
from .link import SERVO_MAX, SERVO_MIN, MotionController
from .protocol import Motion


class CalibrationError(RuntimeError):
    pass


class CarNotMoving(CalibrationError):
    """运动指令发了，画面却几乎没变：轮子架空、电量不足、前方有障碍或指令没送到。"""


@dataclass
class CalibrationReport:
    result: dict = field(default_factory=dict)  # 测到的参数，可直接写进 PatrolConfig
    errors: list[str] = field(default_factory=list)
    not_moving: bool = False  # 车身不动：不能开始巡检
    cancelled: bool = False


class Calibrator:
    def __init__(
        self,
        hub: FrameHub,
        ctl: MotionController,
        sleep: Callable[[float], None] = time.sleep,
        log: Callable[[str], None] = lambda msg: None,
        aborted: Callable[[], bool] = lambda: False,
        on_step: Callable[[str], None] = lambda name: None,
    ):
        self.hub, self.ctl, self.sleep, self.log = hub, ctl, sleep, log
        self.aborted, self.on_step = aborted, on_step  # aborted：用户停止、急停、手动接管

    # ---------------- 整体流程 ----------------
    def run(
        self, hfov: float, pan_sign: int, center: int, drive: bool = True, heading: bool = False
    ) -> CalibrationReport:
        """依次标定；某一步失败就保留原值继续下一步，车身不动或被取消则立即结束。

        heading（前进测车头方向）默认不做：麦轮前进时会偏航，真车上两次测出 +20° 和 -26°，
        不可靠。舵机中心改为在控制台手动 Set center。
        """
        rep = CalibrationReport()
        cur = {"hfov_deg": hfov, "pan_sign": pan_sign, "servo_center": center}
        steps = [("camera servo", lambda: self.servo(cur["servo_center"]))]
        if drive and heading:
            steps.append(
                (
                    "heading",
                    lambda: self.heading(cur["servo_center"], cur["hfov_deg"], cur["pan_sign"]),
                )
            )
        if drive:
            steps.append(
                ("turning", lambda: self.rotate(cur["hfov_deg"], center=cur["servo_center"]))
            )
        try:
            for name, step in steps:
                self.on_step(name)
                try:
                    found = step()
                except CarNotMoving as exc:
                    rep.errors.append(f"{name}: {exc}")
                    rep.not_moving = True
                    break
                except CalibrationError as exc:
                    if self.aborted():
                        rep.cancelled = True
                        break
                    rep.errors.append(f"{name}: {exc}")
                    continue
                rep.result.update(found)
                cur.update(found)
        finally:
            self.ctl.release()
            self.ctl.set_servo(cur["servo_center"])
        return rep

    # ---------------- 画面 ----------------
    def _fresh(self, settle: float):
        """等动作稳定，再取一张之后才到的新画面（灰度 float32）。"""
        import cv2
        import numpy as np

        self.sleep(settle)
        if self.aborted():
            raise CalibrationError("cancelled")
        seq = self.hub.seq
        for _ in range(3):  # 最多等 3 次，丢一两帧也能拿到
            jpeg, seq2 = self.hub.wait_new(seq, timeout=1.0)
            if jpeg is not None and seq2 != seq:
                img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
                if img is not None:
                    return img.astype("float32")
        raise CalibrationError("no fresh camera frames")

    def _still(self, settle: float = 0.8):
        """取一帧并顺便测静止时的画面噪声（相邻两帧的差），判断「车到底动没动」用。"""
        a = self._fresh(settle)
        return a, image_change(a, self._fresh(0.0))

    def _pulse(self, motion: Motion, ms: int) -> None:
        if not self.ctl.pulse(motion, ms):
            raise CalibrationError("blocked by emergency stop")

    @staticmethod
    def _moved(change: float, noise: float) -> bool:
        return change >= max(0.01, 4 * noise)

    # ---------------- 1. 舵机：视场角 + 方向 ----------------
    def servo(self, center: int, step: int = 6) -> dict:
        """在舵机中心附近测；那里测出的视场角不合理（舵机可能被支架卡住）就换到 90° 附近再测。"""
        found = {}
        for at in dict.fromkeys((center, 90)):  # 去重并保持顺序
            dx, width = self._servo_shift(at - step, at + step)
            hfov = width * 2 * step / abs(dx) if abs(dx) >= 2 else float("inf")
            self.log(f"calib servo around {at}: {2 * step} deg -> {dx:+.1f}px (fov {hfov:.0f} deg)")
            if 35 <= hfov <= 110:
                found = {
                    "hfov_deg": round(hfov, 1),
                    "pan_sign": 1 if dx < 0 else -1,
                }  # 右转时景物左移
                break
            if at == center and at != 90:
                self.log(
                    f"calib servo barely moves around {center}: camera may hit the mount there"
                )
        self.ctl.set_servo(center)
        if not found:
            raise CalibrationError("image shift not measurable (low texture, or servo not moving)")
        return found

    def _servo_shift(self, a: int, b: int, n: int = 3) -> tuple[float, int]:
        shifts, width = [], 320
        for _ in range(n):
            self.ctl.set_servo(a)
            fa = self._fresh(0.8)
            self.ctl.set_servo(b)
            fb = self._fresh(0.8)
            width = fa.shape[1]
            dx, resp = image_shift(fa, fb)
            if resp > 0.05:
                shifts.append(dx)
        return (statistics.median(shifts) if shifts else 0.0), width

    # ---------------- 2. 车头方向：扩展焦点 → 舵机中心 ----------------
    def heading(self, center: int, hfov: float, pan_sign: int) -> dict:
        """前进测扩展焦点，换算成舵机中心。最多两轮：焦点在画面边缘时估计偏差大，
        第一轮偏得多就把舵机转过去，让焦点回到画面中央再测一次（中央最准）。"""
        ms = 250
        for _ in range(2):
            offset, ms = self._heading_offset(center, hfov, ms)
            center = max(SERVO_MIN, min(SERVO_MAX, round(center + pan_sign * offset)))
            if abs(offset) <= 5:
                break
        return {"servo_center": center}

    def _heading_offset(self, servo: int, hfov: float, ms: int) -> tuple[float, int]:
        """舵机停在 servo，前进一小段再退回，返回车实际前进方向在画面里偏右多少度。

        时长自适应：走太远特征点跟丢就缩短，几乎没动就加长（最多试 3 次）。
        测不出来只算这一步失败、保留原中心；「车到底动没动」交给转动那一步判定。
        """
        self.ctl.set_servo(servo)
        why = "no attempt"
        for _ in range(3):
            before, noise = self._still()
            self._pulse(Motion.FORWARD, ms)
            after = self._fresh(ms / 1000 + 0.6)
            self._pulse(Motion.BACKWARD, ms)  # 退回原位
            self._fresh(ms / 1000 + 0.6)
            change, foe = image_change(before, after), focus_of_expansion(before, after)
            if foe is not None and foe.spread_deg <= 20 and self._moved(change, noise):
                break
            if not self._moved(change, noise):
                ms, why = min(int(ms * 1.8), 800), f"barely moved in {ms} ms"
            else:
                ms, why = max(int(ms * 0.5), 80), f"moved too far in {ms} ms to track"
            self.log(f"calib heading: {why}, retry with {ms} ms")
        else:
            raise CalibrationError(f"forward motion not measurable ({why})")
        if not foe.expanding:
            raise CalibrationError(
                "image contracted while driving forward: forward/backward swapped?"
            )
        offset = (foe.x / before.shape[1] - 0.5) * hfov
        self.log(
            f"calib heading at servo {servo}: expansion x={foe.x:.0f}px ({offset:+.1f} deg, "
            f"{foe.tracks} tracks, spread {foe.spread_deg:.0f} deg, {ms} ms)"
        )
        if abs(offset) > hfov / 2:
            raise CalibrationError(f"heading {offset:+.0f} deg is outside the view")
        return offset, ms

    # ---------------- 3. 原地转动：转速 + 转向方向 ----------------
    def rotate(self, hfov: float, center: int, n: int = 8) -> dict:
        """左右交替小转。脉冲时长自适应：每下要转 3°~25°（太大相位相关测不准，太小噪声大）。"""
        self.ctl.set_servo(center)
        prev, noise = self._still()
        ms, rates, signs, changes = 80, [], [], []
        for i in range(n):
            right = i % 2 == 0  # 左右交替，转完大致回到原朝向
            self._pulse(Motion.ROTATE_RIGHT if right else Motion.ROTATE_LEFT, ms)
            cur = self._fresh(ms / 1000 + 0.7)
            dx, resp = image_shift(prev, cur)
            deg, change = abs(dx) * hfov / cur.shape[1], image_change(prev, cur)
            changes.append(change)
            self.log(f"calib rotate {'R' if right else 'L'} {ms}ms: {deg:.1f} deg conf {resp:.2f}")
            if resp > 0.05 and 3 <= deg <= 25:
                rates.append(deg / (ms / 1000))
                signs.append((1 if dx < 0 else -1) * (1 if right else -1))  # 右转时景物左移 = +1
            elif self._moved(change, noise) and (resp <= 0.05 or deg > 25):
                ms = max(int(ms * 0.6), 40)  # 画面变化大却测不准：转太多了
            else:
                ms = min(int(ms * 1.6), 500)  # 几乎没转：加长
            prev = cur
            if len(rates) >= 4:
                break
        if not self._moved(max(changes), noise):
            raise CarNotMoving(
                "did not turn (wheels lifted, battery low, or commands not delivered)"
            )
        if len(rates) < 2:
            raise CalibrationError("rotation not measurable (low texture?)")
        return {
            "rotate_deg_per_s": round(statistics.median(rates), 1),
            "rotate_sign": 1 if sum(signs) >= 0 else -1,
        }
