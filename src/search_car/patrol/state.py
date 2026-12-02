"""状态机的可变状态：当前阶段的计数器（_State）和正在执行的分段动作（_Rotation）。"""

from __future__ import annotations

from dataclasses import dataclass, field

from .config import SERVO_CENTER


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
    rate: float = 0.0  # 这次按多少度/秒算的脉冲（途中刹车时据此估已经转了多少）


@dataclass
class _State:
    phase: str = "IDLE"
    detours: int = 0  # 这次靠近横移绕障碍物几次了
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
