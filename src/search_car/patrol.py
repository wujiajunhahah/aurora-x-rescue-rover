"""巡检扫描：停-看-动，保证覆盖不漏，确认目标后把车头对准目标。

设计要点（来源见 docs/PATROL.md）：
- 小车没有编码器和 IMU，车身转角是开环的、不准；舵机角度是我们发的，是准的。
  所以「看哪里」主要靠舵机扫视，车身只做大步旋转，靠视野重叠容忍转角误差。
- 只用动作结束、画面稳定之后才到达的帧做判断（运动中的帧只当线索，不用来排除方向）。
- 单帧命中不算数：同一位置连续若干帧都看到才确认，防止误检把车引走。
- 对准时故意欠补偿（增益 < 1），转完再看、再小步修正，转角误差被视觉反馈消掉。
- 靠近时由固件判断「到了」：电脑开启到达闸门，固件前进时超声波到设定距离就停车并播放到达灯语；
  电脑看到连续两个前进脉冲前后画面几乎不变，就知道车已被闸门停住，进入 ARRIVED。

坐标约定：角度单位为度，向右为正。
- 视线相对车头：pan = pan_sign * (舵机角度 - 90)
- 目标相对视线：(cx - 0.5) * hfov，cx 为检测框中心的归一化横坐标（0 左，1 右）
- heading：车身朝向的开环估计（只累加发出的转动量），只用于覆盖统计
"""

from __future__ import annotations

import math
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

SERVO_CENTER = 90


@dataclass(frozen=True)
class Detection:
    """一个检测结果；坐标都已归一化到 0~1。"""

    cx: float
    cy: float
    w: float
    h: float
    conf: float
    label: str = "person"


@dataclass
class PatrolConfig:
    # ---- 需要实测标定的量 ----
    hfov_deg: float = 55.0  # 摄像头水平视场角（tools/calibrate_camera.py）
    pan_sign: int = 1  # 舵机角度增大时视线向右为 +1
    rotate_sign: int = 1  # 「右转」指令让视线在画面里向右转为 +1（每次巡检会用小转一下自检并纠正）
    probe_deg: float = 12.0  # 转向自检的小转角度
    rotate_deg_per_s: float = 70.0  # 原地旋转角速度（默认速度 75/255 下）
    frame_latency_s: float = 0.2  # 画面从拍摄到电脑收到的延迟
    # ---- 扫描 ----
    viewpoints: tuple[int, ...] = (35, 62, 90, 118, 145)
    servo_settle_s: float = 0.3
    body_settle_s: float = 0.45
    frames_per_view: int | None = None  # None：按 detect_prob 自动算，使漏看概率 < 10%
    view_timeout_s: float = 2.5  # 等不到新帧就放弃这个视点（不计入覆盖）
    body_step_deg: float = 120.0
    drive: bool = True  # False：只转摄像头舵机找，车轮一概不动（桌面实验用）
    max_revolutions: int = 2
    keep_searching: bool = (
        False  # True：扫完一整圈没找到不结束，重置覆盖图接着找（演示用，控制台默认开）
    )
    # ---- 转身途中发现目标就刹车 ----
    turn_interrupt: bool = True
    interrupt_unseen: float = (
        0.3  # 只有落在「还没看过」的方向（覆盖图概率高于它）才刹车，避免被同一处误检反复叫停
    )
    stop_latency_s: float = 0.15  # 停车指令从电脑到车的延迟（预测刹停后目标方位用）
    # ---- 确认 ----
    min_conf: float = 0.45  # 扫描时：置信度至少这么高才算候选
    track_conf: float = 0.25  # 确认/对准/靠近时：已经锁定目标，门槛放低，避免时有时无就跟丢
    confirm_frames: int = 3
    confirm_window: int = 8  # 发现候选后停下来最多看这么多帧，其中 confirm_frames 帧检到就算确认
    confirm_miss_limit: int | None = None  # None：按 detect_prob 自动放宽，检测器越弱允许的漏帧越多
    confirm_max_jump_deg: float = 12.0  # 连续帧之间目标方位跳动超过它就不算同一个目标
    recenter_beyond: float = 0.25  # 候选偏离画面中心超过画面宽度的 25% 时，先转舵机让它居中
    # ---- 覆盖统计 ----
    bins: int = 24  # 每格 15°
    detect_prob: float = 0.7  # 单帧检测率的保守估计（实测后填写，它决定每个视点看几帧）
    fov_use: float = 0.8  # 只把画面中间 80% 计入「已看过」，边缘检测不可靠
    residual_done: float = 0.05
    # ---- 对准 ----
    align_gain: float = 0.7
    align_deadband_deg: float = 6.0
    align_confirm_frames: int = 2
    align_max_steps: int = 14  # 车身转动次数上限（舵机交接要多转几次）
    relay_step_deg: int = 15  # 对准时舵机每次朝正前方挪多少度（目标在画面里随之移动，仍在视野内）
    lost_frames: int = 6
    # ---- 靠近（对准之后；approach=False 时停在 LOCKED） ----
    approach: bool = True
    arrive_cm: int = 40  # 到达距离：固件按超声波判断，对人建议 ≥ 40 cm
    approach_ms: tuple[int, int, int] = (800, 550, 350)  # 尺寸 <far_size、<close_size、其余
    size_metric: str = "w"  # 用框宽（人）还是框高（瓶子这种细长物体）判断远近
    far_size: float = 0.2
    approach_realign_deg: float = 10.0  # 靠近中偏差超过它就先原地修正
    approach_max_steps: int = 60
    close_size: float = 0.45  # 尺寸超过它算「很近」（人约 1 m 内）
    arrive_box_h: float | None = None  # 设了就加一条视觉到达：框高 ≥ 它且对准时停车（小目标用）
    approach_blind_steps: int = 6  # 很近时只拍到腿、检测不到，最多再盲走几步（固件闸门兜底）
    # 「没走动」判定：前进前后画面签名的差异小于 max(stall_floor, stall_noise_k × 静止时的噪声)，
    # 且检测框没有变大（stall_growth），就认为车被固件闸门停住了
    stall_floor: float = 0.003
    stall_noise_k: float = 4.0
    stall_growth: float = 0.03
    stall_confirm: int = 2
    # ---- 脉冲 ----
    min_pulse_ms: int = 60
    max_pulse_ms: int = 800
    pulse_gap_s: float = 0.06

    def view_frames(self) -> int:
        if self.frames_per_view:
            return self.frames_per_view
        b = min(max(self.detect_prob, 0.05), 0.95)
        return max(2, math.ceil(math.log(0.1) / math.log(1 - b)))

    def miss_limit(self) -> int:
        if self.confirm_miss_limit:
            return self.confirm_miss_limit
        b = min(max(self.detect_prob, 0.05), 0.95)
        return max(2, round(self.confirm_frames * (1 - b) / b) + 1)


class Actuator(Protocol):
    def set_servo(self, angle: int) -> None: ...

    def rotate(self, direction: int, ms: int) -> bool:
        """原地转动 ms 毫秒；direction=+1 右转，-1 左转。返回 False 表示被急停拦下。"""
        ...

    def stop(self) -> None: ...

    def forward(self, ms: int) -> bool:
        """前进 ms 毫秒；返回 False 表示被急停拦下。"""
        ...

    def signal(self, pattern: str) -> None:
        """板载声光：off / search / found / approach / arrived / stopped。"""
        ...

    def arm_arrival(self, cm: int) -> None:
        """开启（cm>0）或关闭（0）固件的到达闸门。"""
        ...


def sig_diff(a, b) -> float:
    """两张画面签名（缩略灰度图展平，0~1）的平均绝对差；长度不同视为差异很大。"""
    if a is None or b is None or len(a) != len(b) or not len(a):
        return 1.0
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def wrap(deg: float) -> float:
    return (deg + 180.0) % 360.0 - 180.0


@dataclass
class _Rotation:
    direction: int
    chunks: list[int]
    next_at: float = 0.0
    kind: str = "rotate"  # rotate / forward
    t0: float = 0.0  # 开始转的时刻
    deg: float = 0.0  # 计划转角（画面坐标，正 = 视线向右）
    heading0: float = 0.0  # 开始转时的车头朝向估计


@dataclass
class _State:
    phase: str = "IDLE"
    message: str = "Idle"
    sector: int = 0
    vp_order: list[int] = field(default_factory=list)
    vp_idx: int = 0
    servo: int = SERVO_CENTER
    ready_at: float = 0.0
    view_started: float = 0.0
    view_frames: int = 0
    confirm_hits: int = 0
    confirm_misses: int = 0
    last_rel: float | None = None
    align_steps: int = 0
    align_ok: int = 0
    lost: int = 0
    result: str | None = None
    approach_steps: int = 0
    stall: int = 0
    blind: int = 0
    stall_check: bool = False


class Patrol:
    """非阻塞状态机：由后台线程周期调用 step(now)；检测线程调用 on_frame(t, dets)。"""

    def __init__(
        self, actuator: Actuator, cfg: PatrolConfig | None = None, log: Callable | None = None
    ):
        self.act, self.cfg = actuator, cfg or PatrolConfig()
        self._log = log or (lambda msg: None)
        self._lock = threading.RLock()
        self._frames: list[tuple[float, list[Detection], object]] = []
        self.s = _State()
        self.heading = 0.0
        self.p = [1.0] * self.cfg.bins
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
        self.armed = False

    # ---------------- 对外接口 ----------------
    def start(self, now: float) -> None:
        with self._lock:
            self.s = _State()
            self.heading, self.p, self._rot = 0.0, [1.0] * self.cfg.bins, None
            self.started_at, self.now, self.target_rel, self.last_det = now, now, None, None
            self.finished_at = None
            self._frames.clear()
            self.events.clear()
            self.last_size, self._sig_last, self._sig_ref = 0.0, None, None
            self.act.arm_arrival(0)  # 无论之前状态如何，先解除固件的到达锁定
            self.armed = False
            self._reset_selfcal()
            self.act.signal("search")
            self._begin_sector(now, order=list(self.cfg.viewpoints))
            self._event("Patrol started")

    def stop(self, reason: str = "Stopped", by_user: bool = False) -> None:
        """中止巡检。用户主动停止 → 灯灭；急停、人工接管等保护性停止 → 琥珀色「保护停车」。"""
        with self._lock:
            if self.active:
                self.act.stop()
                self._finish("ABORTED", reason, signal="off" if by_user else "stopped")

    def release_arrival(self) -> None:
        """到达后人工接管时调用：关闭闸门，解除固件对前进的锁定。"""
        with self._lock:
            self._arm(0)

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
                "coverage": [round(x, 3) for x in self.p],
                "residual": round(max(self.p), 3),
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
        self.rot_sign, self.pan_sign, self.rate_scale = self.cfg.rotate_sign, self.cfg.pan_sign, 1.0
        self._dir_known, self._relay = False, None

    def _rate(self) -> float:
        return self.cfg.rotate_deg_per_s * self.rate_scale

    # ---------------- 扫描 ----------------
    def _pan(self, servo: int) -> float:
        return self.pan_sign * (servo - SERVO_CENTER)

    def _begin_sector(self, now: float, order: list[int]) -> None:
        self.s.vp_order, self.s.vp_idx = order, 0
        self._goto_viewpoint(now)

    def _goto_viewpoint(self, now: float) -> None:
        servo = self.s.vp_order[self.s.vp_idx]
        moved = servo != self.s.servo
        if moved:
            self._win_sig = None
        self.s.servo = servo
        self.act.set_servo(servo)
        settle = (self.cfg.servo_settle_s if moved else 0.0) + self.cfg.frame_latency_s
        self.s.ready_at = now + settle
        self.s.view_started, self.s.view_frames = now, 0
        self.s.confirm_hits = self.s.confirm_misses = 0
        self.s.phase = "SCAN"
        self.s.message = (
            f"Scanning sector {self.s.sector + 1}, view {self.s.vp_idx + 1}/{len(self.s.vp_order)}"
        )

    def _best(self, dets: list[Detection], conf: float | None = None) -> Detection | None:
        conf = self.cfg.min_conf if conf is None else conf
        good = [d for d in dets if d.conf >= conf]
        return max(good, key=lambda d: (d.conf, d.h)) if good else None

    def _size(self, det: Detection) -> float:
        return det.h if self.cfg.size_metric == "h" else det.w

    def _rel_of(self, det: Detection) -> float:
        return self._pan(self.s.servo) + (det.cx - 0.5) * self.cfg.hfov_deg

    def _on_fresh_frame(self, now: float, dets: list[Detection], sig=None) -> None:
        tracking = self.s.phase != "SCAN"
        det = self._best(dets, self.cfg.track_conf if tracking else None)
        if det is not None:
            self.last_det = det
        if sig is not None:
            if self._win_sig is not None:  # 车没动时相邻两帧的差 = 画面噪声
                d = sig_diff(sig, self._win_sig)
                self.noise = d if self.noise is None else 0.8 * self.noise + 0.2 * d
            self._sig_last, self._win_sig = sig, sig
        ph = self.s.phase
        if ph == "APPROACH":
            self._on_approach_frame(now, det, sig)
            return
        if ph == "SCAN":
            if det is not None:
                rel = self._rel_of(det)
                self.s.phase, self.s.confirm_misses, self.s.last_rel = "CONFIRM", 0, rel
                if abs(det.cx - 0.5) > self.cfg.recenter_beyond and self._recenter(now, rel):
                    self.s.confirm_hits = 0
                    self.s.message = f"Candidate at {rel:+.0f} deg near the edge, centering camera"
                else:
                    self.s.confirm_hits = 1
                    self.s.message = (
                        f"Candidate at {rel:+.0f} deg, confirming 1/{self.cfg.confirm_frames}"
                    )
                return
            self.s.view_frames += 1
            if self.s.view_frames >= self.cfg.view_frames():
                self._mark_seen(self.s.view_frames)
                self._next_viewpoint(now)
        elif ph == "CONFIRM":
            rel = self._rel_of(det) if det is not None else None
            if rel is not None and (
                self.s.confirm_hits == 0
                or abs(rel - self.s.last_rel) <= self.cfg.confirm_max_jump_deg
            ):
                self.s.confirm_hits += 1
                self.s.last_rel = rel
                hits, need = self.s.confirm_hits, self.cfg.confirm_frames
                self.s.message = f"Candidate at {rel:+.0f} deg, confirming {hits}/{need}"
                if self.s.confirm_hits >= self.cfg.confirm_frames:
                    self._found(now, rel)
            else:
                self.s.confirm_misses += 1
                allowed = max(
                    self.cfg.miss_limit(), self.cfg.confirm_window - self.cfg.confirm_frames
                )
                if self.s.confirm_misses > allowed:
                    self._event(f"Candidate at {self.s.last_rel:+.0f} deg not confirmed")
                    self._next_viewpoint(now)  # 不计入覆盖：这个方向还可能有目标
        elif ph == "PROBE":
            self._on_probe_frame(now, det)
        elif ph == "ALIGN":
            self._on_align_frame(now, det)

    def _recenter(self, now: float, rel: float) -> bool:
        """把舵机转到让候选位于画面中央；舵机到不了（超出 35~145）或已经很近时返回 False。"""
        want = int(round(SERVO_CENTER + rel * self.pan_sign))
        want = max(min(self.cfg.viewpoints), min(max(self.cfg.viewpoints), want))
        if abs(want - self.s.servo) < 6:
            return False
        self.s.servo, self._win_sig = want, None
        self.act.set_servo(want)
        self.s.ready_at = now + self.cfg.servo_settle_s + self.cfg.frame_latency_s
        self.s.view_started = now
        return True

    def _mark_seen(self, frames: int) -> None:
        """把当前视野（只取中间部分）里的方位格的「目标仍可能在这里」概率乘以 (1-b)^帧数。"""
        center = self.heading + self._pan(self.s.servo)
        half = self.cfg.hfov_deg * self.cfg.fov_use / 2
        width = 360.0 / self.cfg.bins
        keep = (1 - self.cfg.detect_prob) ** frames
        for i in range(self.cfg.bins):
            if abs(wrap((i + 0.5) * width - center)) <= half:
                self.p[i] *= keep

    def _next_viewpoint(self, now: float) -> None:
        self.s.vp_idx += 1
        if self.s.vp_idx < len(self.s.vp_order):
            self._goto_viewpoint(now)
            return
        if not self.cfg.drive:  # 只扫不走：舵机能看到的约 150° 扫完就结束
            self._finish("NOT_FOUND", "Camera-only scan done, no target in front")
            return
        # 这个朝向扫完了：决定是否结束，否则车身转一大步
        self.s.sector += 1
        sectors_per_rev = math.ceil(360.0 / self.cfg.body_step_deg)
        done_rev = self.s.sector >= sectors_per_rev
        swept = done_rev and max(self.p) < self.cfg.residual_done
        if self.cfg.keep_searching and (swept or self.s.sector >= sectors_per_rev):
            self.p, self.s.sector = [1.0] * self.cfg.bins, 0
            self._event("No target in a full sweep, searching again")
        elif swept:
            self._finish("NOT_FOUND", "Scanned all directions, no target")  # 琥珀色，不是警笛
            return
        elif self.s.sector >= sectors_per_rev * self.cfg.max_revolutions:
            self._finish("NOT_FOUND", f"No target after {self.cfg.max_revolutions} revolutions")
            return
        self.s.phase = "TURN"
        self.s.message = f"Turning {self.cfg.body_step_deg:.0f} deg to the next sector"
        # 先「扭头」：摄像头转向转动方向一侧，新方向一进视野就能看到（转身途中发现目标会刹车）
        lead = max(self.cfg.viewpoints, key=lambda v: self._pan(v) * self.cfg.body_step_deg)
        if lead != self.s.servo:
            self.s.servo, self._win_sig = lead, None
            self.act.set_servo(lead)
        self._start_rotation(now, self.cfg.body_step_deg)

    def _check_timeouts(self, now: float) -> None:
        if (
            self.s.phase in ("SCAN", "CONFIRM")
            and now - self.s.view_started > self.cfg.view_timeout_s
        ):
            self._event(f"No fresh frames at servo {self.s.servo}, skipped")
            self._next_viewpoint(now)
        elif (
            self.s.phase in ("ALIGN", "PROBE")
            and now - self.s.view_started > self.cfg.view_timeout_s * 2
        ):
            self._lost(now, "No fresh frames while aligning")
        elif self.s.phase == "APPROACH" and now - self.s.view_started > self.cfg.view_timeout_s * 2:
            self._approach_lost(now, "No fresh frames while approaching")

    # ---------------- 转动 ----------------
    def _start_rotation(self, now: float, deg: float) -> None:
        """把转角换算成脉冲时长，按 max_pulse_ms 切块依次发出；转完后等画面稳定。"""
        direction = 1 if deg > 0 else -1
        total = abs(deg) / self._rate() * 1000
        total = max(total, self.cfg.min_pulse_ms)
        chunks = []
        while total > 0:
            c = min(total, self.cfg.max_pulse_ms)
            chunks.append(max(int(round(c)), self.cfg.min_pulse_ms))
            total -= c
        planned = direction * sum(chunks) / 1000 * self._rate()
        heading0, self.heading = self.heading, self.heading + planned
        self._win_sig = None
        # direction 是画面坐标里的方向；rot_sign 把它换成「左转/右转」指令（自检会纠正它）
        self._rot = _Rotation(
            direction * self.rot_sign, chunks, next_at=now, t0=now, deg=planned, heading0=heading0
        )
        self._step_rotation(now)

    def _step_rotation(self, now: float) -> None:
        rot = self._rot
        if rot is None or now < rot.next_at:
            return
        if not rot.chunks:
            self._rot = None
            self._after_rotation(now)
            return
        ms = rot.chunks.pop(0)
        ok = self.act.forward(ms) if rot.kind == "forward" else self.act.rotate(rot.direction, ms)
        if not ok:
            self._rot = None
            self._finish("ABORTED", "Blocked by emergency stop")
            return
        rot.next_at = now + ms / 1000 + self.cfg.pulse_gap_s

    # ---------------- 转身途中刹车 ----------------
    def _turned_at(self, rot: _Rotation, t: float) -> float:
        """t 时刻这次转动已经转了多少度（画面坐标，带正负）。"""
        done = min(abs(rot.deg), self._rate() * max(0.0, t - rot.t0))
        return math.copysign(done, rot.deg)

    def _turn_interrupted(self, now: float) -> bool:
        """车身大步转向时也看每一帧：新方向上出现目标就立即停车，舵机转过去确认。"""
        rot, width = self._rot, 360.0 / self.cfg.bins
        frames, self._frames = self._frames, []
        for t, dets, _sig in frames:
            det = self._best(dets)
            if det is None or t < rot.t0:
                continue
            t_cap = t - self.cfg.frame_latency_s  # 这帧实际拍摄的时刻
            offset = self._pan(self.s.servo) + (det.cx - 0.5) * self.cfg.hfov_deg
            bearing = rot.heading0 + self._turned_at(rot, t_cap) + offset  # 目标的世界方位
            if self.p[int((bearing % 360) // width) % self.cfg.bins] < self.cfg.interrupt_unseen:
                continue  # 刚看过、判定没有目标的方向：不为它刹车
            self._rot = None
            self.act.stop()
            t_stop = now + self.cfg.stop_latency_s
            self.heading = rot.heading0 + self._turned_at(rot, t_stop)
            rel = bearing - self.heading  # 刹停后目标相对车头的方位（扣掉延迟期间多转的角度）
            self._event(f"Target spotted while turning, stopped (predicted {rel:+.0f} deg)")
            self._begin_here(now)
            self.s.phase, self.s.confirm_hits, self.s.confirm_misses = "CONFIRM", 0, 0
            self.s.last_rel = rel
            self._recenter(now, rel)
            settle = now + self.cfg.body_settle_s + self.cfg.frame_latency_s
            self.s.ready_at, self.s.view_started = max(self.s.ready_at, settle), now
            self.s.message = f"Spotted something at {rel:+.0f} deg while turning, confirming"
            return True
        return False

    def _begin_here(self, now: float) -> None:
        """在当前朝向开一个新扇区（转身被打断时用），确认失败就从这里接着扫。"""
        order = list(self.cfg.viewpoints)
        if self.s.servo != order[0]:
            order.reverse()
        self.s.vp_order, self.s.vp_idx = order, 0
        self._frames.clear()

    def _after_rotation(self, now: float) -> None:
        self._frames.clear()
        if self.s.phase == "TURN":
            order = list(self.cfg.viewpoints)
            if self.s.servo != order[0]:
                order.reverse()  # 蛇形扫描：舵机从当前一端开始，少走回头路
            self.s.ready_at = now + self.cfg.body_settle_s + self.cfg.frame_latency_s
            self._begin_sector(now, order)
            self.s.ready_at = max(
                self.s.ready_at, now + self.cfg.body_settle_s + self.cfg.frame_latency_s
            )
        elif self.s.phase in ("ALIGN", "PROBE"):
            self.s.ready_at = now + self.cfg.body_settle_s + self.cfg.frame_latency_s
            self.s.view_started, self.s.align_ok, self.s.lost = now, 0, 0
        elif self.s.phase == "APPROACH":
            self.s.ready_at = now + self.cfg.body_settle_s + self.cfg.frame_latency_s
            self.s.view_started = now

    # ---------------- 发现与对准 ----------------
    def _found(self, now: float, rel: float) -> None:
        self.target_rel = rel
        self._event(f"Target confirmed at {rel:+.0f} deg")
        self.act.signal("found")
        if self.cfg.drive and not self._dir_known:
            # 转向自检：舵机不动，车身朝目标小转一下。转对了，目标在画面里应向反方向移动；
            # 移动量 / 指令转角 = 实际转速倍率
            self.s.phase, self.s.lost = "PROBE", 0
            self._probe_cx = self.last_det.cx if self.last_det else 0.5
            self._probe_turn = math.copysign(self.cfg.probe_deg, rel or 1.0)
            self.s.message = "Target found, checking turn direction"
            self._start_rotation(now, self._probe_turn)
            return
        self._begin_align(now, rel)

    def _on_probe_frame(self, now: float, det: Detection | None) -> None:
        if det is None:
            self.s.lost += 1
            if self.s.lost >= self.cfg.lost_frames:
                self._lost(now, "Target lost while checking turn direction")
            return
        moved = (det.cx - self._probe_cx) * self.cfg.hfov_deg
        turned = abs(self._probe_turn)
        if abs(moved) >= 3:
            self.rate_scale = min(max(abs(moved) / turned, 0.4), 3.0)
        if abs(moved) >= 3 and (moved > 0) == (self._probe_turn > 0):
            self.rot_sign = -self.rot_sign
            self.heading -= 2 * self._probe_turn
            self._event(f"Turn direction was reversed (target moved {moved:+.0f} deg), corrected")
        else:
            self._event(f"Turn direction OK (target moved {moved:+.0f} deg)")
        if self.rate_scale != 1.0:
            self._event(f"Turn rate x{self.rate_scale:.2f} vs calibration")
        self._dir_known = True
        self._begin_align(now, self._rel_of(det))

    def _begin_align(self, now: float, rel: float) -> None:
        self.target_rel = rel
        if not self.cfg.drive:  # 只扫不走：舵机对准目标就结束，不转车身
            want = int(round(SERVO_CENTER + rel * self.pan_sign))
            self.s.servo = max(min(self.cfg.viewpoints), min(max(self.cfg.viewpoints), want))
            self.act.set_servo(self.s.servo)
            self._finish("LOCKED", f"Target at {rel:+.0f} deg, camera pointed at it", None)
            return
        # 舵机交接对准：舵机先不回正，只按目标在画面里的偏移转车身；居中后舵机朝正前方挪一步，
        # 再转车身把目标拉回中央……直到舵机回到 90°。全程只用画面偏移，不依赖舵机方向和转速标定。
        self.s.phase, self.s.align_steps, self.s.align_ok, self.s.lost = "ALIGN", 0, 0, 0
        self._relay = None
        self.s.message = f"Target at {rel:+.0f} deg, turning to face it"
        self.s.ready_at = now + self.cfg.frame_latency_s
        self.s.view_started = now

    def _on_align_frame(self, now: float, det: Detection | None) -> None:
        if det is None:
            self.s.lost += 1
            if self.s.lost >= self.cfg.lost_frames:
                self._lost(now, "Target lost while aligning")
            return
        self.s.lost = 0
        e = (det.cx - 0.5) * self.cfg.hfov_deg
        if self._relay is not None:  # 舵机刚挪过：目标该往 expect 方向移，反了说明舵机方向标反
            expect, e0 = self._relay
            self._relay = None
            moved = e - e0
            if abs(moved) >= 4 and (moved > 0) != (expect > 0):
                self.pan_sign = -self.pan_sign
                self._event(
                    f"Servo direction was reversed (target moved {moved:+.0f} deg), corrected"
                )
        self.target_rel = self._pan(self.s.servo) + e
        if abs(e) > self.cfg.align_deadband_deg:
            self.s.align_ok = 0
            if self.s.align_steps >= self.cfg.align_max_steps:
                if self.s.servo == SERVO_CENTER and abs(e) <= 2.5 * self.cfg.align_deadband_deg:
                    self._aligned(now, f"Roughly facing the target ({e:+.0f} deg)")
                else:
                    self._lost(now, "Could not center the target")
                return
            self.s.align_steps += 1
            self.s.message = f"Offset {e:+.0f} deg, corrective turn {self.s.align_steps}"
            self._start_rotation(now, self.cfg.align_gain * e)
            return
        if self.s.servo != SERVO_CENTER:
            gap = SERVO_CENTER - self.s.servo
            step = int(math.copysign(min(self.cfg.relay_step_deg, abs(gap)), gap))
            self._relay = (-self.pan_sign * step, e)
            self.s.servo, self._win_sig = self.s.servo + step, None
            self.act.set_servo(self.s.servo)
            self.s.ready_at = now + self.cfg.servo_settle_s + self.cfg.frame_latency_s
            self.s.view_started, self.s.align_ok = now, 0
            self.s.message = f"Centered in view, handing over to the body (servo {self.s.servo})"
            return
        self.s.align_ok += 1
        ok, need = self.s.align_ok, self.cfg.align_confirm_frames
        self.s.message = f"Centered ({e:+.0f} deg), holding {ok}/{need}"
        if self.s.align_ok >= self.cfg.align_confirm_frames:
            self._aligned(now, f"Facing the target ({e:+.0f} deg)")

    # ---------------- 靠近与到达 ----------------
    def _aligned(self, now: float, msg: str) -> None:
        if not self.cfg.approach:
            self._finish("LOCKED", msg, signal=None)
            return
        self._event(msg)
        self.s.phase, self.s.approach_steps, self.s.stall, self.s.blind = "APPROACH", 0, 0, 0
        self.s.lost = 0
        self._arm(self.cfg.arrive_cm)
        self.act.signal("approach")
        self._forward(now)

    def _forward(self, now: float) -> None:
        far, mid, near = self.cfg.approach_ms
        size, close = self.last_size, self.cfg.close_size
        ms = far if size < self.cfg.far_size else mid if size < close else near
        self.s.approach_steps += 1
        self.s.message = f"Approaching, step {self.s.approach_steps} ({ms} ms)"
        self._sig_ref, self.s.stall_check, self._win_sig = self._sig_last, True, None
        self._rot = _Rotation(1, [ms], next_at=now, kind="forward")
        self._step_rotation(now)

    def _on_approach_frame(self, now: float, det: Detection | None, sig) -> None:
        if self.s.stall_check:  # 前进脉冲之后的第一帧：车有没有动？
            self.s.stall_check = False
            if sig is not None and self._sig_ref is not None:
                thr = max(self.cfg.stall_floor, self.cfg.stall_noise_k * (self.noise or 0.0))
                grew = (
                    det is not None
                    and self.last_size > 0
                    and self._size(det) > self.last_size * (1 + self.cfg.stall_growth)
                )
                diff = sig_diff(sig, self._sig_ref)
                moved = grew or diff >= thr
                self.s.stall = 0 if moved else self.s.stall + 1
                if not moved:
                    self._event(f"No movement after forward step (diff {diff:.4f} < {thr:.4f})")
                if self.s.stall >= self.cfg.stall_confirm:
                    msg = "Arrived: stopped at the set distance"
                    self._finish("ARRIVED", msg, signal="arrived")
                    return
        if self.s.approach_steps >= self.cfg.approach_max_steps:
            self._finish("ABORTED", "Approach took too many steps")
            return
        if det is None:
            self.s.lost += 1
            if (
                self.last_size >= self.cfg.close_size
                and self.s.blind < self.cfg.approach_blind_steps
            ):
                self.s.blind += 1
                self._forward(now)  # 太近只拍到腿：慢慢再走，固件闸门会在设定距离停住
                self.s.message = "Very close, creeping forward"
            elif self.s.lost >= self.cfg.lost_frames:
                self._approach_lost(now, "Target lost while approaching")
            return
        self.s.lost = self.s.blind = 0
        self.last_size = self._size(det)
        e = (det.cx - 0.5) * self.cfg.hfov_deg
        self.target_rel = e
        if abs(e) > self.cfg.approach_realign_deg:
            self.s.message = f"Drifted {e:+.0f} deg, correcting before moving on"
            self._start_rotation(now, self.cfg.align_gain * e)
        elif self.cfg.arrive_box_h and det.h >= self.cfg.arrive_box_h:
            self.act.stop()  # 视觉到达：小目标超声波可能测不到，靠框高判断
            self._finish("ARRIVED", f"Arrived: target fills {det.h:.0%} of the frame", "arrived")
        else:
            self._forward(now)

    def _approach_lost(self, now: float, why: str) -> None:
        self._arm(0)
        self.act.signal("search")
        self._lost(now, why)

    def _arm(self, cm: int) -> None:
        if cm or self.armed:
            self.act.arm_arrival(cm)
        self.armed = bool(cm)

    def _lost(self, now: float, why: str) -> None:
        """丢失：从最后已知方向附近重新扫（优先看离它近的视点），并重置覆盖统计。"""
        self._event(why)
        self.last_size = 0.0
        last = self.target_rel or 0.0
        self.target_rel = None
        self.p = [1.0] * self.cfg.bins
        order = sorted(self.cfg.viewpoints, key=lambda v: abs(self._pan(v) - last))
        self.s.sector = 0
        self._begin_sector(now, order)

    # ---------------- 工具 ----------------
    def _finish(self, result: str, message: str, signal: str | None = "stopped") -> None:
        """结束巡检。只有 ARRIVED 会保留到达闸门（固件锁住前进），其余都关闭闸门。"""
        self.s.phase, self.s.result, self.s.message = result, result, message
        self.finished_at = self.now
        self._rot = None
        if result != "ARRIVED":
            self._arm(0)
        if signal:
            self.act.signal(signal)
        self._event(message)

    def _event(self, msg: str) -> None:
        stamp = f"{self.now - self.started_at:5.1f}s" if self.started_at is not None else "  0.0s"
        self.events.append(f"{stamp} {msg}")
        del self.events[:-40]
        self._log(f"patrol: {msg}")


# 不同目标的靠近参数（在 PatrolConfig 默认值之上覆盖；标定文件 config/patrol.json 再覆盖它）
TARGET_PROFILES: dict[str, dict] = {
    "person": {},
    # 瓶子：细长、窄，超声波可能测不到 → 用框高判断远近，并加视觉到达（框高占画面 85%，约 25~30 cm）
    "bottle": {
        "size_metric": "h",
        "far_size": 0.3,
        "close_size": 0.6,
        "arrive_cm": 20,
        "arrive_box_h": 0.85,
        "approach_ms": (600, 400, 250),
        "min_conf": 0.35,
    },
}
TARGET_PROFILES["oolong"] = dict(TARGET_PROFILES["bottle"])
