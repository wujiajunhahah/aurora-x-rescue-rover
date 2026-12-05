"""巡检状态机骨架：对外接口、帧分发、超时、转动执行、丢失与结束。

各阶段的逻辑在混入类里：scan.py（扫描、确认、转身刹车）、align.py（自检、对准）、
approach.py（靠近、到达）。设计要点见 patrol/__init__.py 和 docs/PATROL.md。
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from ..coverage import CoverageMap
from ..detection import Detection
from ..turnmodel import TurnModel
from .actuator import Actuator
from .align import AlignPhase
from .approach import ApproachPhase
from .config import PatrolConfig
from .scan import ScanPhase
from .signature import sig_diff, view_change
from .state import _Rotation, _State


class Patrol(ScanPhase, AlignPhase, ApproachPhase):
    """非阻塞状态机：由后台线程周期调用 step(now)；检测线程调用 on_frame(t, dets)。"""

    def __init__(
        self, actuator: Actuator, cfg: PatrolConfig | None = None, log: Callable | None = None
    ):
        self.act, self.cfg = actuator, cfg or PatrolConfig()
        self.sweeps, self.sweeps_done = 0, 0  # start(sweeps=…) 设定：只扫几整圈
        self.losses = 0  # 这一次巡检跟丢了几次
        self._log = log or (lambda msg: None)
        self._lock = threading.RLock()
        self._frames: list[tuple[float, list[Detection], object]] = []
        self.s = _State()
        self.heading = 0.0
        self.coverage = CoverageMap(self.cfg.bins)
        self._reset_selfcal()
        self._rot: _Rotation | None = None
        self.started_at: float | None = None
        self.finished_at: float | None = None
        self.now = 0.0
        self.last_det: Detection | None = None
        self.target_rel: float | None = None  # 目标相对车头的方位
        self.events: list[str] = []
        self.last_size = 0.0
        self._sig_last = None
        self._sig_ref = None
        self._win_sig = None  # 同一个静止观察窗口里上一帧的签名，用来估计画面噪声
        self.noise: float | None = None
        self._noise_hist: list[float] = []
        self.armed = False

    # ---------------- 对外接口 ----------------
    def start(self, now: float, sweeps: int = 0) -> None:
        """开始巡检。sweeps > 0：所有方向扫满 sweeps 整圈还没找到就结束（NOT_FOUND）。"""
        with self._lock:
            self.sweeps, self.sweeps_done, self.losses = max(0, int(sweeps)), 0, 0
            self.s = _State()
            self.heading, self._rot = 0.0, None
            self.coverage.reset()
            self.started_at, self.now, self.target_rel, self.last_det = now, now, None, None
            self.finished_at = None
            self._frames.clear()
            self.events.clear()
            self.last_size, self._sig_last, self._sig_ref = 0.0, None, None
            self.act.arm_arrival(0)  # 无论之前状态如何，先解除固件的到达锁定
            self.armed = False
            self._reset_selfcal()
            self.act.signal("search")
            self._begin_sector(now, list(self.cfg.viewpoints))
            self._event("Patrol started")

    def stop(self, reason: str = "Stopped", by_user: bool = False) -> None:
        """中止巡检。用户主动停止 → 灯灭；急停、人工接管等保护性停止 → 琥珀色「保护停车」。"""
        with self._lock:
            if self.active:
                self.act.stop()
                self._finish("ABORTED", reason, signal="off" if by_user else "stopped")

    def release_arrival(self) -> None:
        """关闭闸门，解除固件对前进的锁定（到达后人工接管、开巡航、控制台启动时）。

        不看 self.armed，总是发 $A0#：锁定在固件里、跨控制台留着，
        这个控制台未必知道（12-02 17:36）。
        """
        with self._lock:
            self.act.arm_arrival(0)
            self.armed = False

    @property
    def active(self) -> bool:
        return self.s.phase not in ("IDLE", "LOCKED", "NOT_FOUND", "ABORTED", "ARRIVED")

    def on_frame(self, t: float, detections: list[Detection], sig=None) -> None:
        """t：这帧到达电脑的时间；sig：画面签名（用于判断前进后车有没有动），可省略。"""
        with self._lock:
            if self.active:
                self._frames.append((t, list(detections), sig))
                del self._frames[:-30]

    def step(self, now: float) -> None:
        with self._lock:
            self.now = now
            if not self.active:
                return
            if self._rot is not None:
                if (
                    self.s.phase == "TURN"
                    and self.cfg.turn_interrupt
                    and self._turn_interrupted(now)
                ):
                    return
                self._step_rotation(now)
                return
            frames, self._frames = self._frames, []
            for t, dets, sig in frames:
                if t >= self.s.ready_at and self.active and self._rot is None:
                    self._on_fresh_frame(now, dets, sig)
            if self.active and self._rot is None:
                self._check_timeouts(now)

    def status(self) -> dict:
        with self._lock:
            d = self.last_det
            return {
                "phase": self.s.phase,
                "message": self.s.message,
                "result": self.s.result,
                "sector": self.s.sector,
                "viewpoint": self.s.vp_idx,
                "viewpoints": len(self.s.vp_order),
                "servo": self.s.servo,
                "heading_est": round(self.heading % 360, 1),
                "coverage": [round(x, 3) for x in self.coverage.p],
                "residual": round(self.coverage.residual(), 3),
                "target_rel": None if self.target_rel is None else round(self.target_rel, 1),
                "detection": None
                if d is None
                else {"cx": d.cx, "cy": d.cy, "w": d.w, "h": d.h, "conf": d.conf},
                "elapsed": self._elapsed(),
                "approach": {
                    "steps": self.s.approach_steps,
                    "stall": self.s.stall,
                    "size": round(self.last_size, 3),
                    "armed_cm": self.cfg.arrive_cm if self.armed else 0,
                    "noise": None if self.noise is None else round(self.noise, 4),
                },
                "events": self.events[-8:],
            }

    def _elapsed(self) -> float:
        if self.started_at is None:
            return 0.0
        end = self.finished_at if self.finished_at is not None else self.now
        return round(end - self.started_at, 1)

    def _reset_selfcal(self) -> None:
        """每次巡检从标定值出发；自检/对准中按画面实测纠正（转向、舵机方向、转速）。"""
        self.rot_sign, self.pan_sign = self.cfg.rotate_sign, self.cfg.pan_sign
        self.turn = TurnModel(self.cfg.rotate_deg_per_s)
        # 扫描换扇区的大转身只按标定：在线学习只见过对准时 60~90 ms 的小脉冲，
        # 外推到 375 ms 会跳 ±35%
        # （12-02 真车学出 184~322°/s，「转 90°」发成 416~490 ms）；标定本来就是用大脉冲量的
        self.cal_turn = TurnModel(self.cfg.rotate_deg_per_s)
        self._dir_known, self._align_turn = False, None
        self._gate = self.cfg.confirm_max_jump_deg  # 对准时只认预计方位附近的检测
        self._stale, self._fresh_at, self._recover = None, 0.0, False
        self._pending_marks: list[tuple[float, int]] = []  # 扇区扫完再记进覆盖图：(视线方位, 帧数)

    @property
    def rate_scale(self) -> float:
        """实测转速 / 标定转速（报告用）。"""
        return self.turn.rate / self.cfg.rotate_deg_per_s

    # ---------------- 小工具 ----------------
    def _pan(self, servo: int) -> float:
        """舵机角度 → 视线相对车头的方位（画面坐标，正 = 向右）。"""
        return self.pan_sign * (servo - self.cfg.servo_center)

    def _servo_for(self, rel: float) -> int:
        """让视线指向方位 rel 的舵机角度（限制在扫描视点范围内）。"""
        want = int(round(self.cfg.servo_center + rel * self.pan_sign))
        return max(min(self.cfg.viewpoints), min(max(self.cfg.viewpoints), want))

    def _move_servo(self, angle: int) -> bool:
        if angle == self.s.servo:
            return False
        if abs(angle - self.s.servo) >= 10:
            self._expect_change(self.now)
        self.s.servo, self._win_sig = angle, None
        self.act.set_servo(angle)
        return True

    def _expect_change(self, now: float) -> None:
        """刚动过：之后的画面要和动之前不一样才算新鲜（防止卡顿后迟到的旧画面）。"""
        if self._sig_last is not None:
            self._stale = (self._sig_last, now + self.cfg.stale_max_s)

    def _still_stale(self, now: float, sig) -> bool:
        if self._stale is None or sig is None:
            return False
        ref, until = self._stale
        thr = max(self.cfg.stall_floor, self.cfg.stall_noise_k * (self.noise or 0.0))
        if now < until and view_change(sig, ref) < thr:
            return True
        self._stale, self._fresh_at = None, now
        return False

    def _wait(self, now: float, settle: float) -> None:
        """动作之后等 settle 秒画面稳定（再加画面延迟），之后到达的帧才算「新鲜」。"""
        self.s.ready_at = now + settle + self.cfg.frame_latency_s
        self.s.view_started = now

    def _missed(self, now: float, det: Detection | None, why: str) -> bool:
        """跟踪中没看到目标：从最后一次看到（或画面重新可用）起超过 lost_s 秒就判丢失。

        按时间而不是按帧数：真车画面时快时慢（6~75 帧/秒成串到达），帧数不代表过了多久。
        返回这帧是否没看到。
        """
        if det is not None:
            self.s.last_seen = now
            return False
        if self._gone(now):
            self._lost(now, why)
        return True

    def _gone(self, now: float) -> bool:
        return now - max(self.s.last_seen, self.s.ready_at, self._fresh_at) >= self.cfg.lost_s

    def _best(self, dets: list[Detection], conf: float | None = None) -> Detection | None:
        conf = self.cfg.min_conf if conf is None else conf
        good = [d for d in dets if d.conf >= conf]
        return max(good, key=lambda d: (d.conf, d.h)) if good else None

    def _size(self, det: Detection) -> float:
        return det.h if self.cfg.size_metric == "h" else det.w

    def _offset(self, det: Detection) -> float:
        """目标偏离画面中心的角度（正 = 偏右）。"""
        return (det.cx - 0.5) * self.cfg.hfov_deg

    def _rel_of(self, det: Detection) -> float:
        return self._pan(self.s.servo) + self._offset(det)

    def _act_busy(self) -> bool:
        busy = getattr(self.act, "busy", None)
        return bool(busy()) if callable(busy) else False

    # ---------------- 每一帧 ----------------
    def _on_fresh_frame(self, now: float, dets: list[Detection], sig=None) -> None:
        if self._still_stale(now, sig):
            return  # 画面还没变：是动之前拍的旧画面，不算
        tracking = self.s.phase != "SCAN"
        det = self._best(dets, self.cfg.track_conf if tracking else None)
        if det is not None:
            self.last_det = det
        if sig is not None:
            if self._win_sig is not None:  # 车没动时相邻两帧的差 = 画面噪声
                self._noise_hist = (self._noise_hist + [sig_diff(sig, self._win_sig)])[-15:]
                self.noise = sorted(self._noise_hist)[len(self._noise_hist) // 2]
            self._sig_last, self._win_sig = sig, sig
        handler = {
            "SCAN": self._on_scan_frame,
            "CONFIRM": self._on_confirm_frame,
            "PROBE": self._on_probe_frame,
            "ALIGN": self._on_align_frame,
            "APPROACH": self._on_approach_frame,
        }.get(self.s.phase)
        if handler:
            handler(now, det, sig)

    def _check_timeouts(self, now: float) -> None:
        waited, limit = now - self.s.view_started, self.cfg.view_timeout_s
        if self.s.phase in ("SCAN", "CONFIRM") and waited > limit:
            self._event(f"No fresh frames at servo {self.s.servo}, skipped")
            self._next_viewpoint(now)
        elif self.s.phase in ("ALIGN", "PROBE") and waited > 2 * limit:
            self._lost(now, "No fresh frames while aligning")
        elif self.s.phase == "APPROACH" and waited > 2 * limit:
            self._approach_lost(now, "No fresh frames while approaching")

    # ---------------- 转动 ----------------
    def _start_rotation(self, now: float, deg: float, turn: TurnModel | None = None) -> None:
        """把转角换算成脉冲，按 max_pulse_ms 切段；每段等执行器做完再发下一段。

        turn：按哪个转动模型换算（默认在线学习的；扫描大转身传标定的 cal_turn）。
        """
        turn = turn or self.turn
        self._flush_marks()  # 车头一动，之后看到的就不是同一个朝向了：当前扇区先收尾
        direction = 1 if deg > 0 else -1
        total = max(turn.ms(deg), self.cfg.min_pulse_ms)
        chunks = []
        while total > 0:
            c = min(total, self.cfg.max_pulse_ms)
            chunks.append(max(int(round(c)), self.cfg.min_pulse_ms))
            total -= c
        planned = direction * sum(turn.deg(c) for c in chunks)
        heading0, self.heading = self.heading, self.heading + planned
        if self.target_rel is not None:
            self.target_rel -= planned  # 车头转过去了，目标相对车头的方位跟着变
        self._win_sig = None
        # direction 是画面坐标里的方向；rot_sign 把它换成「左转/右转」指令（自检会纠正它）
        self._rot = _Rotation(
            direction * self.rot_sign,
            list(chunks),
            next_at=now,
            t0=now,
            deg=planned,
            heading0=heading0,
            ms=sum(chunks),
            pieces=len(chunks),
            ref=self._sig_last,
            rate=turn.rate,
        )
        self._last_turn_ms = sum(chunks)
        self._step_rotation(now)

    def _step_rotation(self, now: float) -> None:
        rot = self._rot
        if rot is None or now < rot.next_at or self._act_busy():
            return
        if not rot.chunks:
            self._rot = None
            self._after_rotation(now, rot)
            return
        ms = rot.chunks.pop(0)
        ok = self.act.forward(ms) if rot.kind == "forward" else self.act.rotate(rot.direction, ms)
        if not ok:
            self._rot = None
            self._finish("ABORTED", "Blocked by emergency stop")
            return
        rot.next_at = now + ms / 1000 + self.cfg.pulse_gap_s

    def _after_rotation(self, now: float, rot: _Rotation) -> None:
        self._frames.clear()
        if rot.kind == "rotate" and rot.ref is not None:
            self._stale = (rot.ref, now + self.cfg.body_settle_s + self.cfg.stale_max_s)
        if self.s.phase == "TURN":
            self._begin_sector(now, self._snake_order())
        elif self.s.phase in ("ALIGN", "PROBE"):
            self.s.align_ok = 0
        self._wait(now, self.cfg.body_settle_s)

    # ---------------- 闸门、丢失与结束 ----------------
    def _arm(self, cm: int) -> None:
        if cm or self.armed:
            self.act.arm_arrival(cm)
        self.armed = bool(cm)

    def _lost(self, now: float, why: str) -> None:
        """丢失：从最后已知方向附近重新扫（优先看离它近的视点），并重置覆盖统计。"""
        self._event(why)
        self.losses += 1
        if self.sweeps and self.cfg.spot_max_losses and self.losses >= self.cfg.spot_max_losses:
            self._finish("NOT_FOUND", f"Lost it {self.losses}x here, moving on")  # 换个地方再看
            return
        self.last_size = 0.0
        last = self.target_rel or 0.0
        self.target_rel = None
        self.coverage.reset()
        order = sorted(self.cfg.viewpoints, key=lambda v: abs(self._pan(v) - last))
        self.s.sector, self._recover = 0, True
        self._begin_sector(now, order)

    def _finish(self, result: str, message: str, signal: str | None = "stopped") -> None:
        """结束巡检。只有 ARRIVED 会保留到达闸门（固件锁住前进），其余都关闭闸门。"""
        self.s.phase, self.s.result, self.s.message = result, result, message
        self.finished_at = self.now
        self._rot = None
        if result != "ARRIVED":
            self._arm(0)
        if result == "NOT_FOUND" and self.sweeps and signal == "stopped":
            # 找人偶在这个地方没找到，接着去下一个地方：灯保持蓝色呼吸、不响
            # （整轮没找到由 roam.py 收尾时设琥珀色）
            signal = "search"
        if signal:
            self.act.signal(signal)
        self._event(message)

    def _event(self, msg: str) -> None:
        stamp = f"{self.now - self.started_at:5.1f}s" if self.started_at is not None else "  0.0s"
        self.events.append(f"{stamp} {msg}")
        del self.events[:-40]
        self._log(f"patrol: {msg}")
