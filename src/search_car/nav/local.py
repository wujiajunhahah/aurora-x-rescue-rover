"""局部避障：在「车身扫过的通道走得通」的方向里，挑一个离目标方向最近的。

思路来自 VFH（Borenstein & Koren 1991）。

VFH 把障碍物投到一圈角度扇区，选障碍密度低的「山谷」里最接近目标方向的，并按车宽把障碍物扩大。
我们的输入已经是「每个方向能走多远」（FreeSpace），所以对每个候选方向直接算
「车身那么宽的通道里，最近的障碍物在前方多远」，够远才算通。只看中心一条线会擦到侧边的东西。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .types import FreeSpace, wrap


@dataclass(frozen=True)
class LocalConfig:
    robot_half_width_m: float = 0.17  # 车身半径约 0.12 m，再加 5 cm 余量
    need_m: float = 0.35  # 通道至少这么长才算通
    turn_penalty: float = 0.1  # 同样接近目标时，每多转 1° 扣的分（偏好少转）


def corridor(fs: FreeSpace, heading: float, half_width: float, extra=()) -> float:
    """朝 heading 走，车身宽 2×half_width 的通道里最近的障碍物在前方多远。

    extra：画面之外记得的障碍物点 (方位, 距离)，见 memory.py。
    """
    clear = fs.max_range
    for b, d in (*fs.items(), *extra):
        if d >= fs.max_range:
            continue  # 这条射线没碰到东西
        off = math.radians(abs(wrap(b - heading)))
        if off >= math.pi / 2:
            continue
        lateral, ahead = d * math.sin(off), d * math.cos(off)
        if lateral <= half_width:
            clear = min(clear, ahead)
    return clear


def choose_heading(
    fs: FreeSpace,
    goal: float,
    cfg: LocalConfig = LocalConfig(),
    avoid: tuple[tuple[float, float], ...] = (),
    extra: tuple[tuple[float, float], ...] = (),
) -> tuple[float, float] | None:
    """返回 (方向, 这个方向的通道长度)；方向相对车头，离 goal 最近。全堵返回 None。

    avoid：额外要避开的 (方位, 半宽)，例如刚被撞停的方向（那里有画面没看到的东西）。
    extra：画面之外记得的障碍物点，只参与判断通道，不当候选方向（没亲眼看到通，就不往那走）。
    """
    best, best_cost = None, math.inf
    for b, _ in fs.items():
        if any(abs(wrap(b - c)) <= h for c, h in avoid):
            continue
        clear = corridor(fs, b, cfg.robot_half_width_m, extra)
        if clear < cfg.need_m:
            continue
        cost = abs(wrap(b - goal)) + cfg.turn_penalty * abs(b)
        if cost < best_cost:
            best, best_cost = (b, clear), cost
    return best
