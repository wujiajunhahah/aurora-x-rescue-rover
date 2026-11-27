"""限速：看得见多远就走多快。

停车距离 = 反应距离 v·t + 刹车距离 v²/(2a)，必须小于「可走距离 − 余量」：
    v_max = a·(−t + √(t² + 2(d − margin)/a))
t（从画面拍到障碍物到车开始刹车的总延迟）和 a（刹车减速度）
要在真车上测一次（NAVIGATION_PLAN 阶段 1），
在那之前用保守的默认值。
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class SpeedConfig:
    latency_s: float = 0.45  # 画面 0.1~0.4 s + 检测 0.05 s + 指令 0.05 s（待实测）
    decel: float = 1.0  # m/s²，小车断电几乎立停；保守取 1（待实测）
    margin_m: float = 0.27  # 从车中心量：车身半径 0.12 m + 停下后至少留 15 cm（固件急停距离）
    m_per_s_per_unit: float = 0.17 / 75  # 速度指令 75 ≈ 0.17 m/s（粗测）
    speed_min: int = 60  # 再低电机可能起不动
    speed_max: int = 150
    step_max_m: float = 0.3  # 每走一步最多多远（之后停下看一眼）
    look_ahead: float = 0.5  # 每步只走可走距离的一半，留给下一眼修正


def safe_speed(free_m: float, cfg: SpeedConfig = SpeedConfig()) -> float:
    """可走距离 free_m 下的最高安全速度（m/s）；不够余量返回 0。"""
    d = free_m - cfg.margin_m
    if d <= 0:
        return 0.0
    t, a = cfg.latency_s, cfg.decel
    return a * (-t + math.sqrt(t * t + 2 * d / a))


@dataclass(frozen=True)
class Step:
    dist_m: float  # 这一步走多远
    speed: int  # 速度指令（0~255）
    ms: int  # 脉冲时长


def step_for(free_m: float, cfg: SpeedConfig = SpeedConfig()) -> Step | None:
    """按可走距离决定这一步：走多远、多快。走不了返回 None（该原地转向找空隙了）。"""
    v = min(safe_speed(free_m, cfg), cfg.speed_max * cfg.m_per_s_per_unit)
    speed = int(v / cfg.m_per_s_per_unit)
    if speed < cfg.speed_min:
        return None
    dist = min(cfg.step_max_m, (free_m - cfg.margin_m) * cfg.look_ahead)
    if dist < 0.03:
        return None
    return Step(dist, speed, int(dist / (speed * cfg.m_per_s_per_unit) * 1000))
