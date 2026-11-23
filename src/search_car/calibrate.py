"""开车前自动标定：用摄像头自己测视场角、舵机方向、原地转速和转向方向。

原理：相邻两张画面的整体平移用相位相关（cv2.phaseCorrelate）求出。
- 舵机转 Δ 度、画面平移 dx 像素 → 视场角 = 画面宽度 × Δ / |dx|；dx 的正负给出舵机方向 pan_sign。
- 车身右转/左转一个脉冲、画面平移 dx → 转角 = |dx| × 视场角 / 宽度；
  右转时景物左移则 rotate_sign = +1。
  左右交替转，标定完车头大致回到原来的朝向。
对着有纹理、2 m 以外的场景最准；装着模糊膜也能测，只是置信度低一些。
"""

from __future__ import annotations

import statistics
import time
from collections.abc import Callable

from .camera import FrameHub
from .link import MotionController
from .protocol import Motion


class CalibrationError(RuntimeError):
    pass


class Calibrator:
    def __init__(
        self,
        hub: FrameHub,
        ctl: MotionController,
        sleep: Callable[[float], None] = time.sleep,
        log: Callable[[str], None] = lambda msg: None,
        aborted: Callable[[], bool] = lambda: False,
    ):
        self.hub, self.ctl, self.sleep, self.log = hub, ctl, sleep, log
        self.aborted = aborted  # 用户停止、急停、手动接管时返回 True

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

    @staticmethod
    def _shift(a, b) -> tuple[float, float]:
        import cv2

        win = cv2.createHanningWindow(a.shape[::-1], cv2.CV_32F)
        (dx, _), resp = cv2.phaseCorrelate(a, b, win)
        return dx, resp

    # ---------------- 舵机：视场角 + 方向 ----------------
    def servo(self, a: int = 84, b: int = 96, n: int = 3) -> dict:
        shifts, width = [], 320
        try:
            for _ in range(n):
                self.ctl.set_servo(a)
                fa = self._fresh(0.8)
                self.ctl.set_servo(b)
                fb = self._fresh(0.8)
                width = fa.shape[1]
                dx, resp = self._shift(fa, fb)
                self.log(f"calib servo {a}->{b}: shift {dx:+.1f}px conf {resp:.2f}")
                if resp > 0.05:
                    shifts.append(dx)
        finally:
            self.ctl.set_servo(90)
        if not shifts:
            raise CalibrationError("servo: image shift not measurable (low texture?)")
        dx = statistics.median(shifts)
        if abs(dx) < 2:
            raise CalibrationError("servo: image barely moved (servo not powered?)")
        hfov = width * abs(b - a) / abs(dx)
        if not 35 <= hfov <= 110:
            raise CalibrationError(f"servo: implausible field of view {hfov:.0f} deg")
        return {"hfov_deg": round(hfov, 1), "pan_sign": 1 if dx < 0 else -1}

    # ---------------- 车身：转速 + 转向方向 ----------------
    def rotate(self, hfov: float, ms: int = 250, n: int = 6) -> dict:
        rates, signs, width = [], [], 320
        self.ctl.set_servo(90)
        prev = self._fresh(0.8)
        for i in range(n):
            right = i % 2 == 0  # 左右交替，转完大致回到原朝向
            if not self.ctl.pulse(Motion.ROTATE_RIGHT if right else Motion.ROTATE_LEFT, ms):
                raise CalibrationError("rotate: blocked by emergency stop")
            cur = self._fresh(ms / 1000 + 0.7)
            width = cur.shape[1]
            dx, resp = self._shift(prev, cur)
            deg = abs(dx) * hfov / width
            self.log(f"calib rotate {'R' if right else 'L'} {ms}ms: {deg:.1f} deg conf {resp:.2f}")
            if resp > 0.05 and deg > 1:
                rates.append(deg / (ms / 1000))
                # 右转时景物左移（dx<0）= 视线向右 = +1；左转反过来
                signs.append((1 if dx < 0 else -1) * (1 if right else -1))
            prev = cur
        if len(rates) < 2:
            raise CalibrationError("rotate: rotation not measurable (wheels lifted? low texture?)")
        rate = statistics.median(rates)
        return {
            "rotate_deg_per_s": round(rate, 1),
            "rotate_sign": 1 if sum(signs) >= 0 else -1,
        }
