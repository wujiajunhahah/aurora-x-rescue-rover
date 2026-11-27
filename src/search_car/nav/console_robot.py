"""真车适配器：把 ``mission.Robot`` 接到网页控制台（``server.py``）的 HTTP 接口上。

只通过控制台操作小车（同 agent/ 的做法），急停、心跳、超时停车、运行记录都由控制台负责，
导航不碰网络细节。
可走区域感知作为参数传进来（``perceive: 画面 → FreeSpace``），换感知方法不用改这里。

- 看一眼：舵机回正，等一帧「检测器处理过、画面也变了」的新画面 → 感知 + 当前检测结果；
- 扫一圈：舵机在当前朝向扫 5 个角度，车身原地转 180° 再扫，再转 180° 回来（每段 ≤ 30° 的短脉冲）；
- 前进：一个前进脉冲（固件按时长停车）；前后画面几乎不变 = 被固件超声波拦下了；
- 速度：控制台脉冲用固件默认速度 75，所以按 75 的速度换算时长（限速阶段 1 测完刹车再放开）。
"""

from __future__ import annotations

import json
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

from .mission import Seen
from .speed import SpeedConfig, Step
from .types import FreeSpace, wrap


@dataclass(frozen=True)
class ConsoleRobotConfig:
    min_conf: float = 0.35  # 检测置信度至少这么高才当作目标
    arrive_box_h: float = 0.95  # 框高占画面这么多算「已经很近」（人偶，D-025）
    settle_s: float = 0.35  # 动作做完后等车停稳
    fresh_timeout_s: float = 2.5  # 最多等这么久拿新画面
    scan_pans: tuple[int, ...] = (-55, -27, 0, 27, 55)  # 扫一圈时舵机相对中心的角度
    max_turn_chunk_deg: float = 30.0  # 原地转身每段最多转多少
    stall_change: float = 2.0  # 前进前后画面平均灰度差小于它 = 没走动（被拦下）
    default_speed: int = 75  # 控制台脉冲的固件默认速度
    max_pulse_ms: int = 1000  # 控制台单个脉冲上限（link.MAX_PULSE_MS）：更长的拆成几段


class ConsoleRobot:
    def __init__(
        self,
        base: str,
        perceive: Callable[[object], FreeSpace],
        cfg: ConsoleRobotConfig = ConsoleRobotConfig(),
        speed: SpeedConfig = SpeedConfig(),
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.base, self.perceive, self.cfg, self.speed, self.sleep = (
            base,
            perceive,
            cfg,
            speed,
            sleep,
        )
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 不走代理
        st = self._get("/api/status")
        pc = st["patrol_config"]
        self.hfov, self.center = pc["hfov_deg"], pc["servo_center"]
        self.pan_sign, self.rate = pc["pan_sign"], pc["rotate_deg_per_s"]
        self.rot_sign = pc.get("rotate_sign", 1)
        self.t0 = time.monotonic()
        self.servo = None
        self.log: list[str] = []

    # ---------------- HTTP ----------------
    def _get(self, path: str):
        with self._opener.open(self.base + path, timeout=5) as r:
            raw = r.read()
        return raw if path.endswith(".jpg") else json.loads(raw)

    def _post(self, path: str, body: dict) -> dict:
        req = urllib.request.Request(
            self.base + path, data=json.dumps(body).encode(), method="POST"
        )
        req.add_header("Content-Type", "application/json")
        with self._opener.open(req, timeout=5) as r:
            return json.loads(r.read())

    # ---------------- 画面 ----------------
    def _frame(self):
        import cv2
        import numpy as np

        jpeg = self._get("/api/frame.jpg")
        return cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)

    @staticmethod
    def _small(frame):
        import cv2

        g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        return cv2.resize(g, (32, 24), interpolation=cv2.INTER_AREA).astype("float32")

    def _fresh(self, before) -> tuple[object, list[dict]]:
        """等一帧新画面：检测器处理计数变了、而且（给了 before 时）画面和动之前不一样。"""
        seen = self._get("/api/status")["detector"].get("processed", 0)
        t_end = time.monotonic() + self.cfg.fresh_timeout_s
        frame = self._frame()
        while time.monotonic() < t_end:
            self.sleep(0.1)
            st = self._get("/api/status")
            if st["detector"].get("processed", 0) == seen:
                continue
            frame = self._frame()
            if before is None or abs(self._small(frame) - before).mean() > self.cfg.stall_change:
                return frame, st["detector"].get("detections", [])
        return frame, self._get("/api/status")["detector"].get("detections", [])

    def _servo(self, angle: int) -> None:
        if angle != self.servo:
            self._post("/api/servo", {"angle": angle})
            self.servo = angle

    def _wait_idle(self, extra: float) -> None:
        """等控制台把脉冲做完（control.want 回到 STOP），再等车停稳。"""
        t_end = time.monotonic() + 3.0
        while time.monotonic() < t_end:
            if self._get("/api/status")["control"]["want"] == "STOP":
                break
            self.sleep(0.05)
        self.sleep(extra)

    def _target(self, dets: list[dict], pan: float) -> tuple[float | None, bool]:
        good = [d for d in dets if d.get("conf", 0) >= self.cfg.min_conf]
        if not good:
            return None, False
        d = max(good, key=lambda d: d["conf"])
        return pan + (d["cx"] - 0.5) * self.hfov, d["h"] >= self.cfg.arrive_box_h

    # ---------------- Robot 接口 ----------------
    def look(self) -> Seen:
        before = None if self.servo == self.center else self._small(self._frame())
        self._servo(self.center)
        frame, dets = self._fresh(before)
        target, close = self._target(dets, 0.0)
        return Seen(self.perceive(frame), target, close)

    def scan(self) -> Seen:
        bearings, dists, target, close = [], [], None, False
        for half in (0, 1):
            if half:
                self.turn(180.0)
            for p in self.cfg.scan_pans:
                angle = int(round(self.center + self.pan_sign * p))
                before = self._small(self._frame())
                self._servo(angle)
                frame, dets = self._fresh(before)
                fs = self.perceive(frame)
                offset = p + 180.0 * half  # 方位换回「扫描开始时的车头」
                bearings += [wrap(b + offset) for b in fs.bearings]
                dists += list(fs.free_m)
                if target is None:
                    t, c = self._target(dets, offset)
                    if t is not None:
                        target, close = wrap(t), c
        self.turn(180.0)  # 转回扫描开始的朝向（任务层的推算以为车没动）
        self._servo(self.center)
        return Seen(FreeSpace(tuple(bearings), tuple(dists), 2.0), target, close)

    def turn(self, deg: float) -> None:
        left = abs(deg)
        motion = "rotate_right" if deg * self.rot_sign > 0 else "rotate_left"
        while left > 1:
            step = min(self.cfg.max_turn_chunk_deg, left)
            ok = self._post("/api/pulse", {"motion": motion, "ms": int(step / self.rate * 1000)})
            if not ok.get("ok"):
                raise RuntimeError(f"turn refused: {ok}")
            self._wait_idle(self.cfg.settle_s)
            left -= step

    def forward(self, step: Step) -> bool:
        v = self.cfg.default_speed * self.speed.m_per_s_per_unit
        ms = max(60, int(step.dist_m / v * 1000))
        before = self._small(self._frame())
        self._pulses("forward", ms)
        frame, _ = self._fresh(before)
        moved = abs(self._small(frame) - before).mean() > self.cfg.stall_change
        if not moved:
            self.log.append(
                f"{self.clock():.1f}s forward {ms} ms: picture did not change (blocked?)"
            )
        return moved

    def backward(self, dist_m: float) -> None:
        v = self.cfg.default_speed * self.speed.m_per_s_per_unit
        self._pulses("backward", max(60, int(dist_m / v * 1000)))

    def _pulses(self, motion: str, ms: int) -> None:
        """控制台会把超过上限的脉冲截短（车少走、推算以为走够了）：拆成几段依次发。"""
        while ms > 0:
            chunk = min(ms, self.cfg.max_pulse_ms)
            ok = self._post("/api/pulse", {"motion": motion, "ms": chunk})
            if not ok.get("ok"):
                raise RuntimeError(f"{motion} refused: {ok}")
            self._wait_idle(self.cfg.settle_s if chunk == ms else 0.05)
            ms -= chunk

    def clock(self) -> float:
        return time.monotonic() - self.t0

    def stop(self) -> None:
        """出错 / 退出时：急停（控制台锁存，要人工 reset 才能再动）。"""
        try:
            self._post("/api/estop", {})
        except OSError:
            pass
