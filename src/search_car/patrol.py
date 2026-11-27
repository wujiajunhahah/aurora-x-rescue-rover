"""巡检扫描：停-看-动，保证覆盖不漏，确认目标后把车头对准目标。

设计要点（来源见 docs/PATROL.md）：
- 小车没有编码器和 IMU，车身转角按「转速 × 时长」推算（turnmodel.py），不准；舵机角度是准的。
  所以「看哪里」主要靠舵机扫视，车身只做大步旋转。一个朝向扫完，把这个扇区看到的拼成全景，
  与世界全景整体比对（视觉罗盘，compass.py），测出实际转角，校正车头朝向、覆盖图（coverage.py）
  和转动模型（turnmodel.py）。
- 只用动作结束、画面稳定之后才到达的帧做判断（运动中的帧只当线索，不用来排除方向）。
- 单帧命中不算数：同一位置连续若干帧都看到才确认，防止误检把车引走。
- 对准时故意欠补偿（增益 < 1），转完再看、再小步修正，转角误差被视觉反馈消掉。
- 靠近时由固件判断「到了」：电脑开启到达闸门，固件前进时超声波到设定距离就停车并播放到达灯语；
  电脑看到连续两个前进脉冲前后画面几乎不变，就知道车已被闸门停住，进入 ARRIVED。

坐标约定：角度单位为度，向右为正。
- 视线相对车头：pan = pan_sign * (舵机角度 - 90)
- 目标相对视线：(cx - 0.5) * hfov，cx 为检测框中心的归一化横坐标（0 左，1 右）
- heading：车身朝向估计（按转动模型累加，转身后由视觉罗盘校正），用于覆盖统计和转身刹车
"""

from __future__ import annotations

import math
import statistics
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from .compass import Panorama, Strip, profile_of, small_of
from .coverage import CoverageMap, wrap  # noqa: F401  wrap 供外部沿用 patrol.wrap
from .detection import Detection  # noqa: F401  兼容旧的 patrol.Detection
from .turnmodel import TurnModel

SERVO_CENTER = 90


def viewpoints_around(center: int, lo: int = 35, hi: int = 145, step: int = 27) -> tuple[int, ...]:
    """以舵机中心为基准每隔 step 度取一个扫描视点；离限位还差半步以上就把限位也加上。"""
    pts = [center + k * step for k in range(-6, 7) if lo <= center + k * step <= hi]
    if pts[0] - lo > step / 2:
        pts.insert(0, lo)
    if hi - pts[-1] > step / 2:
        pts.append(hi)
    return tuple(pts)


@dataclass
class PatrolConfig:
    # ---- 需要实测标定的量 ----
    hfov_deg: float = 55.0  # 摄像头水平视场角（tools/calibrate_camera.py）
    pan_sign: int = 1  # 舵机角度增大时视线向右为 +1
    servo_center: int = SERVO_CENTER  # 摄像头正对车头时的舵机角度（舵机装配有偏差，按实测设）
    rotate_sign: int = 1  # 「右转」指令让视线在画面里向右转为 +1
    # 发现目标后先小转一下自检转向。转向已经实测标定过（config/patrol.json 有 rotate_sign）就不用：
    # 多一次转动就多一次跟丢的机会（2026-11-26 人偶很近时，自检一转就再也没检到）
    probe_direction: bool = True
    rotate_deg_per_s: float = 200.0  # 原地旋转角速度（默认速度 75/255 下；真车实测约 200）
    frame_latency_s: float = 0.2  # 画面从拍摄到电脑收到的延迟（迟到的旧画面另由 stale_max_s 过滤）
    # ---- 扫描 ----
    viewpoints: tuple[int, ...] = (35, 62, 90, 118, 145)
    servo_settle_s: float = 0.25
    body_settle_s: float = 0.35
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
    # ---- 转身验证：同一舵机角度下，转身前后画面几乎一样 = 车没转 ----
    turn_fail_limit: int = 2  # 罗盘连续几次测出「转身后实际没转」就停止巡检
    compass: bool = False  # 视觉罗盘纠正朝向。真车上视差/畸变让它对不上，默认关，只用转动模型推算
    compass_usual_deg: float = (
        40.0  # 罗盘先在「转角推算误差」常识范围内找（至少 ±40°、或计划转角的一半）
    )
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
    align_gain: float = 0.8  # 每步只转误差的 80%，避免来回过冲
    align_deadband_deg: float = 6.0
    align_confirm_frames: int = 2
    # 每步最多转多少：≈ 一个 80 ms 脉冲（真车实测 15~18°），远小于半个视场，转速估错也甩不丢目标
    align_step_deg: float = 15.0
    align_max_steps: int = 12  # 对准最多转几步（90° 约 6 步 + 几次修正）
    lost_s: float = 1.5  # 跟踪中连续这么久没看到目标就判丢失
    # 舵机挪 ≥ 10° 或车身转动之后，画面必须先「变了」才算新鲜，最多等这么久。
    # 真车画面会卡顿后成串到达，迟到的旧画面会被算到新角度上
    # （2026-11-26：舵机 145° 时用了 65° 时的画面，目标方位错了约 80°）
    stale_max_s: float = 1.2
    # ---- 靠近（对准之后；approach=False 时停在 LOCKED） ----
    approach: bool = True
    arrive_cm: int = 40  # 到达距离：固件按超声波判断，对人建议 ≥ 40 cm
    approach_ms: tuple[int, int, int] = (800, 550, 350)  # 尺寸 <far_size、<close_size、其余
    size_metric: str = "w"  # 用框宽（人）还是框高（瓶子这种细长物体）判断远近
    far_size: float = 0.2
    approach_realign_deg: float = 8.0  # 靠近中偏差超过它就先原地修正（麦轮前进会偏航，每步都看）
    approach_max_steps: int = 60
    close_size: float = 0.45  # 尺寸超过它算「很近」（人约 1 m 内）
    arrive_box_h: float | None = (
        None  # 设了就加一条视觉到达：框高 ≥ 它就算到了（超声波测不到的细目标）
    )
    arrive_frames: int = 1  # 连续几帧框高都够才算视觉到达（贴近时框会跳，人偶用 2）
    final_steps: int = 0  # 视觉到达后再直走几小步（不再修正方向），想停得更近时用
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
        """确认阶段最多容忍几帧没检到：至少给满 confirm_window，检测器弱时再放宽。"""
        if self.confirm_miss_limit:
            return self.confirm_miss_limit
        b = min(max(self.detect_prob, 0.05), 0.95)
        by_rate = max(2, round(self.confirm_frames * (1 - b) / b) + 1)
        return max(by_rate, self.confirm_window - self.confirm_frames)


class Actuator(Protocol):
    def set_servo(self, angle: int) -> None: ...

    def rotate(self, direction: int, ms: int) -> bool:
        """原地转动 ms 毫秒；direction=+1 右转，-1 左转。返回 False 表示被急停拦下。"""
        ...

    def stop(self) -> None: ...

    # 可选：busy() 返回上一个动作是否还在执行（真车上脉冲要走 WiFi，实际开始和结束都比调用晚）。
    # 实现了它，分段转动就等上一段真正做完再发下一段，不会重叠吃掉转角。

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
    a, b = small_of(a), small_of(b)
    if a is None or b is None or len(a) != len(b) or not len(a):
        return 1.0
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def view_change(a, b) -> float:
    """两帧画面差多少：缩略图的平均差，和亮度剖面（有的话）的平均差，取大的。"""
    d = sig_diff(a, b)
    pa, pb = profile_of(a), profile_of(b)
    if pa and pb and len(pa) == len(pb):
        d = max(d, sum(abs(x - y) for x, y in zip(pa, pb)) / len(pa))
    return d


@dataclass
class _Rotation:
    direction: int
    chunks: list[int]
    next_at: float = 0.0
    kind: str = "rotate"  # rotate / forward
    t0: float = 0.0  # 开始转的时刻
    deg: float = 0.0  # 计划转角（画面坐标，正 = 视线向右）
    heading0: float = 0.0  # 开始转时的车头朝向估计
    ms: int = 0  # 计划总时长
    pieces: int = 1  # 分几段发（每段都有一次起转/滑行）
    ref: object = None  # 开始转之前最后一帧的签名
    motion: float | None = None  # 转动途中画面相对 ref 的最大变化（没收到画面就是 None）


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
    last_seen: float = 0.0  # 最近一次看到目标的时刻（跟踪阶段判丢失用）
    result: str | None = None
    approach_steps: int = 0
    stall: int = 0
    blind: int = 0
    full: int = 0  # 连续几帧框高达到视觉到达
    final_left: int = -1  # ≥ 0：已视觉到达，还剩几小步直走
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
        self.coverage = CoverageMap(self.cfg.bins)
        self.pano = Panorama()
        self._strip = Strip(self.cfg.hfov_deg)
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
    def start(self, now: float) -> None:
        with self._lock:
            self.s = _State()
            self.heading, self._rot = 0.0, None
            self.coverage.reset()
            self.pano = Panorama()
            self._strip = Strip(self.cfg.hfov_deg)  # 视场角可能刚被标定改过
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
                self._track_motion()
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
        self._dir_known, self._align_turn = False, None
        self._gate = self.cfg.confirm_max_jump_deg  # 对准时只认预计方位附近的检测
        self._stale, self._fresh_at, self._recover = None, 0.0, False
        self._turn_fail = 0
        self._turn_acc, self._turns_acc = 0.0, 0  # 上次罗盘确认朝向以来：计划转了多少度、转了几次
        self._float = (
            None  # 最近一个没对上世界全景的扇区：(条带, 当时朝向, 当时累计转角, 当时累计次数)
        )
        self._last_turn: _Rotation | None = None
        self._pending_marks: list[
            tuple[float, int]
        ] = []  # 等罗盘校正后再记进覆盖图：(视线方位, 帧数)

    @property
    def rate_scale(self) -> float:
        """实测转速 / 标定转速（报告用）。"""
        return self.turn.rate / self.cfg.rotate_deg_per_s

    def _deadband(self) -> float:
        """对准的允许误差：车身最小一步转多少，误差就不必比它的六成更小（否则只会来回过冲）。"""
        step = 0.6 * self.turn.deg(self.cfg.min_pulse_ms)
        return min(max(self.cfg.align_deadband_deg, step), 2 * self.cfg.align_deadband_deg)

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

    def _snake_order(self) -> list[int]:
        """蛇形扫描：从离当前舵机近的那一端开始，少走回头路。"""
        order = list(self.cfg.viewpoints)
        if abs(self.s.servo - order[-1]) < abs(self.s.servo - order[0]):
            order.reverse()
        return order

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

    # ---------------- 扫描与确认 ----------------
    def _begin_sector(self, now: float, order: list[int]) -> None:
        self.s.vp_order, self.s.vp_idx = order, 0
        self._goto_viewpoint(now)

    def _goto_viewpoint(self, now: float) -> None:
        moved = self._move_servo(self.s.vp_order[self.s.vp_idx])
        self._wait(now, self.cfg.servo_settle_s if moved else 0.0)
        self.s.view_frames = self.s.confirm_hits = self.s.confirm_misses = 0
        self.s.phase = "SCAN"
        n, i = len(self.s.vp_order), self.s.vp_idx + 1
        self.s.message = (
            f"Lost it: looking where it was last seen, view {i}/{n}"
            if self._recover
            else f"Scanning sector {self.s.sector + 1}, view {i}/{n}"
        )

    def _on_scan_frame(self, now: float, det: Detection | None, sig) -> None:
        profile = profile_of(sig)
        if profile is not None and self.s.view_frames == 0:  # 每个视点取第一帧拼进扇区全景
            self._strip.add_view(self._pan(self.s.servo), profile)
        if det is None:
            self.s.view_frames += 1
            if self.s.view_frames >= self.cfg.view_frames():
                self._mark_seen(self.s.view_frames)
                self._next_viewpoint(now)
            return
        rel = self._rel_of(det)
        self._confirm(now, rel, recenter=abs(det.cx - 0.5) > self.cfg.recenter_beyond)

    def _confirm(self, now: float, rel: float, recenter: bool) -> None:
        """停下确认候选；离画面中心远就先把舵机转过去（第一帧不计数）。"""
        self.s.phase, self.s.confirm_misses, self.s.last_rel = "CONFIRM", 0, rel
        if recenter and self._move_servo(self._servo_for(rel)):
            self._wait(now, self.cfg.servo_settle_s)
            self.s.confirm_hits = 0
            self.s.message = f"Candidate at {rel:+.0f} deg, centering camera"
        else:
            self.s.confirm_hits = 1
            self.s.message = f"Candidate at {rel:+.0f} deg, confirming 1/{self.cfg.confirm_frames}"

    def _on_confirm_frame(self, now: float, det: Detection | None, sig) -> None:
        rel = self._rel_of(det) if det is not None else None
        same = rel is not None and (
            self.s.confirm_hits == 0 or abs(rel - self.s.last_rel) <= self.cfg.confirm_max_jump_deg
        )
        if not same:
            self.s.confirm_misses += 1
            if self.s.confirm_misses > self.cfg.miss_limit():
                self._event(f"Candidate at {self.s.last_rel:+.0f} deg not confirmed")
                self._next_viewpoint(now)  # 不计入覆盖：这个方向还可能有目标
            return
        self.s.confirm_hits += 1
        self.s.last_rel = rel
        hits, need = self.s.confirm_hits, self.cfg.confirm_frames
        self.s.message = f"Candidate at {rel:+.0f} deg, confirming {hits}/{need}"
        if hits >= need:
            self._found(now, rel)

    def _mark_seen(self, frames: int) -> None:
        """当前视野（只取中间部分）看了 frames 帧都没目标。先暂存，扇区结束、罗盘确认朝向后再记。"""
        self._pending_marks.append((self._pan(self.s.servo), frames))

    def _mark(self, center: float, frames: int) -> None:
        keep = (1 - self.cfg.detect_prob) ** frames
        self.coverage.mark(center, self.cfg.hfov_deg * self.cfg.fov_use / 2, keep)

    def _flush_marks(self) -> None:
        for pan, frames in self._pending_marks:
            self._mark(self.heading + pan, frames)
        self._pending_marks = []

    def _next_viewpoint(self, now: float) -> None:
        self.s.vp_idx += 1
        if self.s.vp_idx < len(self.s.vp_order):
            self._goto_viewpoint(now)
            return
        if not self.cfg.drive:  # 只扫不走：舵机能看到的约 150° 扫完就结束
            self._finish("NOT_FOUND", "Camera-only scan done, no target in front")
            return
        # 这个朝向扫完了：先让罗盘确认朝向、把覆盖记上，再决定是否结束
        if self._close_strip():
            return
        self.s.sector += 1
        per_rev = math.ceil(360.0 / self.cfg.body_step_deg)
        swept = self.s.sector >= per_rev and self.coverage.residual() < self.cfg.residual_done
        if self.cfg.keep_searching and (swept or self.s.sector >= 2 * per_rev):
            self.coverage.reset()
            self.s.sector = 0
            self._event("No target in a full sweep, searching again")
        elif swept:
            self._finish("NOT_FOUND", "Scanned all directions, no target")  # 琥珀色，不是警笛
            return
        elif self.s.sector >= per_rev * self.cfg.max_revolutions:
            self._finish("NOT_FOUND", f"No target after {self.cfg.max_revolutions} revolutions")
            return
        self._turn_to_next_sector(now)

    def _turn_to_next_sector(self, now: float) -> None:
        self._recover = False
        self.s.phase = "TURN"
        self.s.message = f"Turning {self.cfg.body_step_deg:.0f} deg to the next sector"
        # 先「扭头」：摄像头转向转动一侧，新方向一进视野就能看到（转身途中发现目标会刹车）
        lead = max(self.cfg.viewpoints, key=lambda v: self._pan(v) * self.cfg.body_step_deg)
        self._move_servo(lead)
        self._start_rotation(now, self.cfg.body_step_deg)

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
    def _start_rotation(self, now: float, deg: float) -> None:
        """把转角换算成脉冲，按 max_pulse_ms 切段；每段等执行器做完再发下一段。"""
        if self._close_strip():  # 车头一动，之后看到的就不是同一个朝向了：当前扇区先收尾
            return
        direction = 1 if deg > 0 else -1
        total = max(self.turn.ms(deg), self.cfg.min_pulse_ms)
        chunks = []
        while total > 0:
            c = min(total, self.cfg.max_pulse_ms)
            chunks.append(max(int(round(c)), self.cfg.min_pulse_ms))
            total -= c
        planned = direction * sum(self.turn.deg(c) for c in chunks)
        heading0, self.heading = self.heading, self.heading + planned
        self._turn_acc, self._turns_acc = self._turn_acc + planned, self._turns_acc + 1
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
        self._last_turn = rot
        if rot.kind == "rotate" and rot.ref is not None:
            self._stale = (rot.ref, now + self.cfg.body_settle_s + self.cfg.stale_max_s)
        if self.s.phase == "TURN":
            self._begin_sector(now, self._snake_order())
        elif self.s.phase in ("ALIGN", "PROBE"):
            self.s.align_ok = 0
        self._wait(now, self.cfg.body_settle_s)

    def _track_motion(self) -> None:
        """转动途中画面相对转前的最大变化：分辨「车没转」和「转了整整一圈」（罗盘看两者一样）。"""
        rot = self._rot
        for t, _dets, sig in self._frames:
            if sig is not None and rot.ref is not None and t >= rot.t0:
                change = sig_diff(sig, rot.ref)
                rot.motion = change if rot.motion is None else max(rot.motion, change)

    # ---------------- 视觉罗盘 ----------------
    def _close_strip(self) -> bool:
        """当前扇区收尾：与世界全景比对确认朝向，记覆盖，解读实际转角。返回是否已结束巡检。

        对不上世界全景时（转了太多、重叠不够），就和上一个同样没对上的扇区（浮动参照）比：
        测不出绝对朝向，但能测出这两次之间实际转了多少，转动模型照样能学，等转回重叠的方向再对齐。
        """
        strip, self._strip = self._strip, Strip(self.cfg.hfov_deg)
        if not self.cfg.compass:  # 不用罗盘：覆盖图按推算朝向记
            self._flush_marks()
            self._turn_acc, self._turns_acc = 0.0, 0
            return False
        if len(strip) == 0:
            self._flush_marks()
            return False
        if self.pano.empty:  # 第一个扇区就是基准
            self.pano.add(strip, self.heading)
            self._flush_marks()
            self._turn_acc, self._turns_acc = 0.0, 0
            return False
        planned, turns, rot = self._turn_acc, self._turns_acc, self._last_turn
        fix = self._match(self.pano, strip, planned)
        if fix is not None:  # 对上世界全景：朝向校正到绝对值
            self.heading += fix.correction
            self._flush_marks()
            self.pano.add(strip, self.heading)
            self._turn_acc, self._turns_acc, self._float = 0.0, 0, None
            return self._judge_turn(planned, planned + fix.correction, turns, rot, fix.score)
        floating, self._float = self._float, (strip, self.heading, 0.0, 0)
        if floating is not None:
            ref, ref_heading, f_planned, f_turns = floating
            tmp = Panorama()
            tmp.add(ref, ref_heading)
            planned_rel = self._turn_acc - f_planned  # 浮动参照之后计划转了多少
            rel = self._match(tmp, strip, planned_rel)
            if rel is not None:  # 只对上浮动参照：相对转角可信，绝对朝向仍是推算的
                self.heading += rel.correction
                self._turn_acc += rel.correction
                self._float = (strip, self.heading, self._turn_acc, self._turns_acc)
                self._flush_marks()
                self._event("Compass: matched the previous sector only (heading not anchored yet)")
                return self._judge_turn(
                    planned_rel, planned_rel + rel.correction, turns - f_turns, rot, rel.score
                )
        self._float = (strip, self.heading, self._turn_acc, self._turns_acc)
        self._event("Compass: could not match this sector (low texture?), using estimate")
        self._flush_marks()  # 朝向只是推算的：不拼进世界全景，免得把偏差带进去
        return False

    def _match(self, pano: Panorama, strip: Strip, planned: float):
        """先在常识范围里找；找不到再放开全圈（转反、没转、转了整圈），但要更多重叠、更高匹配度。"""
        usual = max(self.cfg.compass_usual_deg, 0.5 * abs(planned))
        fix = pano.register(strip, self.heading, usual)
        if fix is None:
            fix = pano.register(strip, self.heading, 180, min_overlap=45, min_score=0.95)
        b = pano.last
        if b is not None:  # 最佳候选的分数（不论是否采信），日后用真车数据调门槛
            self._log(
                f"patrol: compass best {b.correction:+.0f} deg score {b.score:.3f} z {b.z:.1f} "
                f"margin {b.margin:.2f} overlap {b.overlap} {'accepted' if fix else 'rejected'}"
            )
        return fix

    def _judge_turn(self, planned: float, measured: float, turns: int, rot, score: float) -> bool:
        if turns <= 0:
            return False
        kind, actual = self._interpret_turn(planned, measured, rot)
        return self._act_on_turn(kind, actual, planned, score, rot if turns == 1 else None)

    def _act_on_turn(self, kind: str, actual: float, planned: float, score: float, rot) -> bool:
        """按罗盘的结论处理：没转 → 计数、连续几次就停；转反 → 纠正方向；正常/整圈 → 喂转动模型。"""
        if kind == "stuck":
            self._turn_fail += 1
            self._event(f"Car did not seem to turn (compass: {actual:+.0f} of {planned:+.0f} deg)")
            if self._turn_fail >= self.cfg.turn_fail_limit:
                self.act.stop()
                self._finish(
                    "ABORTED",
                    "The car is not turning: wheels lifted, battery low, or commands not delivered",
                )
                return True
            return False
        self._turn_fail = 0
        if kind == "reversed":
            self.rot_sign = -self.rot_sign
            self._dir_known = True
            self._event(
                f"Turn direction was reversed (compass: {actual:+.0f} of {planned:+.0f}), fixed"
            )
            return False
        if kind in ("turned", "spun") and rot is not None and rot.ms:  # 只用单次、完整的转动来学
            expect = self.turn.deg(rot.ms) + (rot.pieces - 1) * self.turn.coast
            if 0.25 <= abs(actual) / max(expect, 1.0) <= 4.0:  # 只用合理的观测，宁缺毋滥
                self.turn.observe(rot.ms, abs(actual) - (rot.pieces - 1) * self.turn.coast)
        if kind != "short":
            what = "spun a full circle" if kind == "spun" else "turned"
            self._event(
                f"Compass: {what} {actual:+.0f} deg (planned {planned:+.0f}, match {score:.2f}), "
                f"turn rate now {self.turn.rate:.0f} deg/s"
            )
        return False

    def _interpret_turn(self, planned: float, measured: float, rot) -> tuple[str, float]:
        """罗盘测出的转角（-180~180）怎么理解。

        short：刹车前只转了一点，不判断；stuck：车没转；spun：转了整圈（车比模型快得多，转完回到原样）；
        reversed：往反方向转了；unknown：分不清；turned：正常转动。
        """
        if abs(planned) < 30:
            return "short", measured
        if abs(measured) < 0.25 * abs(planned):
            if rot is None or rot.motion is None:
                return "unknown", measured  # 转动途中没收到画面：不知道，不算失败
            if rot.motion >= max(0.03, 3 * (self.noise or 0.0)):
                return "spun", measured + math.copysign(
                    360.0, planned
                )  # 途中画面变化大，转完却回到原样
            return "stuck", measured
        if measured * planned < 0 and abs(measured) >= 20:
            return "reversed", measured
        return "turned", measured

    # ---------------- 转身途中刹车 ----------------
    def _turned_at(self, rot: _Rotation, t: float) -> float:
        """t 时刻这次转动已经转了多少度（画面坐标，带正负）。"""
        done = min(abs(rot.deg), self.turn.rate * max(0.0, t - rot.t0))
        return math.copysign(done, rot.deg)

    def _turn_interrupted(self, now: float) -> bool:
        """车身大步转向时也看每一帧：新方向上出现目标就立即停车，舵机转过去确认。"""
        rot = self._rot
        frames, self._frames = self._frames, []
        for t, dets, _sig in frames:
            det = self._best(dets)
            if det is None or t < rot.t0:
                continue
            t_cap = t - self.cfg.frame_latency_s  # 这帧实际拍摄的时刻
            bearing = rot.heading0 + self._turned_at(rot, t_cap) + self._rel_of(det)  # 世界方位
            if self.coverage.at(bearing) < self.cfg.interrupt_unseen:
                continue  # 刚看过、判定没有目标的方向：不为它刹车
            self._rot = None
            self.act.stop()
            self.heading = rot.heading0 + self._turned_at(rot, now + self.cfg.stop_latency_s)
            rel = bearing - self.heading  # 刹停后目标相对车头的方位（扣掉延迟期间多转的角度）
            self._event(f"Target spotted while turning, stopped (predicted {rel:+.0f} deg)")
            self.s.vp_order, self.s.vp_idx = self._snake_order(), 0  # 确认失败就从这里接着扫
            # 只转了一部分：计划转角改按估计记；时长不完整，不用来学转速
            self._turn_acc += (self.heading - rot.heading0) - rot.deg
            self._last_turn = _Rotation(rot.direction, [], deg=self.heading - rot.heading0)
            self._confirm(now, rel, recenter=True)
            self.s.confirm_hits = 0  # 预测的方位可能有偏差：刹停后的第一帧不做跳变检查
            self._wait(now, self.cfg.body_settle_s)
            self.s.message = f"Spotted something at {rel:+.0f} deg while turning, confirming"
            return True
        return False

    # ---------------- 发现、自检与对准 ----------------
    def _found(self, now: float, rel: float) -> None:
        self.target_rel = rel
        self._event(f"Target confirmed at {rel:+.0f} deg")
        self.act.signal("found")
        if self.cfg.drive and self.cfg.probe_direction and not self._dir_known:
            # 转向自检：舵机不动，车身朝目标小转一下。转对了，目标在画面里应向反方向移动；
            # 移动量 / 指令转角 = 实际转速倍率
            self.s.phase = "PROBE"
            self._probe_cx = self.last_det.cx if self.last_det else 0.5
            # 只转最短的一个脉冲：车比标定快很多时，固定转角会把目标直接转出画面
            self._probe_turn = math.copysign(self.turn.deg(self.cfg.min_pulse_ms), rel or 1.0)
            self.s.message = "Target found, checking turn direction"
            self._start_rotation(now, self._probe_turn)
            self._probe_ms = self._last_turn_ms
            return
        self._begin_align(now, rel)

    def _on_probe_frame(self, now: float, det: Detection | None, sig) -> None:
        if self._missed(now, det, "Target lost while checking turn direction"):
            return
        moved = (det.cx - self._probe_cx) * self.cfg.hfov_deg
        if abs(moved) >= 3:
            # 转速：只信合理的读数。比预测慢一半以上多半是测错了（真车用了旧画面，读出 x0.47）；
            # 快很多是可能的（真车实测比默认快约 3 倍，D-018）
            ratio = abs(moved) / max(self.turn.deg(self._probe_ms), 1.0)
            if 0.5 <= ratio <= 6.0:
                self.turn.observe(self._probe_ms, abs(moved))
            if (moved > 0) == (self._probe_turn > 0):
                self.rot_sign = -self.rot_sign
                self.heading -= 2 * self._probe_turn
                self._event(
                    f"Turn direction was reversed (target moved {moved:+.0f} deg), corrected"
                )
            else:
                self._event(f"Turn direction OK (target moved {moved:+.0f} deg)")
        else:
            self._event(f"Turn direction OK (target moved {moved:+.0f} deg)")
        if self.rate_scale != 1.0:
            self._event(f"Turn rate x{self.rate_scale:.2f} vs calibration")
        self._dir_known = True
        self._begin_align(now, self._rel_of(det))

    def _begin_align(self, now: float, rel: float) -> None:
        """对准（同厂商颜色/人脸跟随的思路：摄像头固定朝前，车身按画面偏移转，直到目标在中央）。

        舵机先回正，此后画面中心 = 车头。车身每次最多转 align_step_deg（不到半个视场），
        转完看一眼再决定下一步：转速估得再不准，目标也不会一步被甩出画面。
        """
        self.target_rel = rel
        if not self.cfg.drive:  # 只扫不走：舵机对准目标就结束，不转车身
            self._move_servo(self._servo_for(rel))
            self._finish("LOCKED", f"Target at {rel:+.0f} deg, camera pointed at it", None)
            return
        self.s.phase, self.s.align_steps, self.s.align_ok = "ALIGN", 0, 0
        self._move_servo(self.cfg.servo_center)
        self._align_turn = None
        if abs(rel) <= self._deadband():
            self.s.message = f"Target at {rel:+.0f} deg, already facing it"
            self._wait(now, self.cfg.servo_settle_s)
            return
        self._align_step(now, rel, measured=True)

    def _align_step(self, now: float, e: float, measured: bool) -> None:
        """朝目标转一步：误差的 align_gain 倍，最多 align_step_deg。measured：e 是这一帧实测的。"""
        step = self.cfg.align_step_deg
        deg = max(-step, min(step, self.cfg.align_gain * e))
        self.s.align_steps += 1
        where = f"Target at {e:+.0f} deg" if measured else f"Out of view, expected at {e:+.0f} deg"
        self.s.message = f"{where}, turning {deg:+.0f} (step {self.s.align_steps})"
        self._start_rotation(now, deg)
        self._align_turn = (e, self._last_turn_ms) if measured else None
        self._gate = max(self.cfg.confirm_max_jump_deg, 0.6 * abs(deg))

    def _on_align_frame(self, now: float, det: Detection | None, sig) -> None:
        expect = self.target_rel or 0.0
        out_of_view = abs(expect) > 0.4 * self.cfg.hfov_deg
        if det is not None and abs(self._rel_of(det) - expect) > self._gate:
            if out_of_view and det.conf >= self.cfg.min_conf:
                # 以为目标还在画面外，画面里却有一个很确定的目标：
                # 预计方位错了（比如用了旧画面），以画面为准
                self._event(
                    f"Target is at {self._rel_of(det):+.0f} deg, not {expect:+.0f} as expected"
                )
            else:
                det = None  # 离预计方位太远：多半是误检
        if det is None:
            self.s.align_ok = 0  # 「稳住」要连续几帧都看到，零星误检凑不出来
            if out_of_view and self.s.align_steps < self.cfg.align_max_steps:
                self._align_step(now, expect, measured=False)  # 目标预计还在画面外：接着朝它转
            else:
                self._missed(now, det, "Target lost while aligning")
            return
        self.s.last_seen, self._gate = now, self.cfg.confirm_max_jump_deg
        e = self._rel_of(det)  # 舵机在中心：就是目标相对车头的方位
        self.target_rel = e
        self._learn_turn_rate(e)
        if abs(e) <= self._deadband():
            self.s.align_ok += 1
            # 已经很近：检测时有时无，凑不齐连续几帧；框这么大又在中央，不会是误检，一帧就够
            close = self._size(det) >= self.cfg.close_size
            ok, need = self.s.align_ok, 1 if close else self.cfg.align_confirm_frames
            self.s.message = f"Facing the target ({e:+.0f} deg), holding {ok}/{need}"
            if ok >= need:
                self._aligned(now, f"Facing the target ({e:+.0f} deg)")
            return
        self.s.align_ok = 0
        if self.s.align_steps >= self.cfg.align_max_steps:
            if abs(e) <= 2.5 * self._deadband():
                self._aligned(now, f"Roughly facing the target ({e:+.0f} deg)")
            else:
                self._lost(now, "Could not center the target")
            return
        self._align_step(now, e, measured=True)

    def _learn_turn_rate(self, e: float) -> None:
        """转动后的第一帧：目标方位变了多少 = 车身实际转了多少，喂给转动模型（每转一次学一次）。

        麦轮起转和惯性滑行让转角和脉冲时长不成比例，只靠开头一次自检不够。
        """
        if self._align_turn is None:
            return
        e0, ms = self._align_turn
        self._align_turn = None
        turned = e0 - e
        if abs(turned) < 1.0 or turned * e0 < 0:
            return  # 几乎没动或往反方向动：交给丢失处理，别把模型带偏
        if not 0.5 <= abs(turned) / max(self.turn.deg(ms), 1.0) <= 2.0:
            return  # 和预测差太多：多半测错了（认错目标），宁缺毋滥
        before = (self.turn.rate, self.turn.coast)
        self.turn.observe(ms, abs(turned))
        if abs(self.turn.rate / before[0] - 1) > 0.15 or abs(self.turn.coast - before[1]) > 3:
            self._event(
                f"Turn model {self.turn.rate:.0f} deg/s + {self.turn.coast:.0f} deg coast "
                f"(x{self.rate_scale:.2f} vs calibration)"
            )

    # ---------------- 靠近与到达 ----------------
    def _aligned(self, now: float, msg: str) -> None:
        if not self.cfg.approach:
            self._finish("LOCKED", msg, signal=None)
            return
        self._event(msg)
        self.s.phase, self.s.approach_steps, self.s.stall, self.s.blind = "APPROACH", 0, 0, 0
        self.s.full, self.s.final_left, self._recent_e = 0, -1, []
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
        if self.s.final_left >= 0:  # 已视觉到达：直走最后几小步就停，不再看框（贴近时框会乱跳）
            self._final_step(now)
            return
        if det is None:
            if (
                self.last_size >= self.cfg.close_size
                and self.s.blind < self.cfg.approach_blind_steps
            ):
                self.s.blind += 1
                self._forward(now)  # 太近只拍到腿：慢慢再走，固件闸门会在设定距离停住
                self.s.message = "Very close, creeping forward"
            elif self._gone(now):
                self._approach_lost(now, "Target lost while approaching")
            return
        self.s.blind, self.s.last_seen = 0, now
        self.last_size = self._size(det)
        e = self._offset(det)
        self.target_rel = e
        full = bool(self.cfg.arrive_box_h) and det.h >= self.cfg.arrive_box_h
        self.s.full = self.s.full + 1 if full else 0
        if self.s.full >= self.cfg.arrive_frames:  # 视觉到达：超声波可能测不到细目标，靠框高判断
            self._event(f"Target fills {det.h:.0%} of the frame")
            self.s.final_left = self.cfg.final_steps
            self._final_step(now)
            return
        limit = max(self.cfg.approach_realign_deg, 0.8 * self.turn.deg(self.cfg.min_pulse_ms))
        self._recent_e = (self._recent_e + [e])[-3:]
        if self.last_size >= self.cfg.close_size:
            # 很近时框忽宽忽窄、中心乱跳（真车单帧 ±10~23°），按单帧修正只会来回扭：
            # 用最近 3 帧的中位数，门槛放宽一半；真偏了照样修，免得斜着蹭过去超声波测不到
            e = statistics.median(self._recent_e)
            limit *= 1.5
        if abs(e) > limit:
            self.s.message = f"Drifted {e:+.0f} deg, correcting before moving on"
            turn = self.cfg.align_gain * e
            self._recent_e = [x - turn for x in self._recent_e]  # 车头转过去了，记下的偏差跟着变
            self._start_rotation(now, turn)
        else:
            self._forward(now)

    def _final_step(self, now: float) -> None:
        if self.s.final_left <= 0:
            self.act.stop()
            self._finish("ARRIVED", "Arrived: target fills the frame", "arrived")
            return
        self.s.final_left -= 1
        self._forward(now)
        self.s.message = f"Almost there, {self.s.final_left + 1} short step(s) to go"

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
        self.coverage.reset()
        order = sorted(self.cfg.viewpoints, key=lambda v: abs(self._pan(v) - last))
        self.s.sector, self._recover = 0, True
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
