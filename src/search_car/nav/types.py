"""导航各模块之间交换的数据结构。

坐标约定：方位、朝向都用「度，顺时针为正」（和巡检一致：正 = 向右）。
世界坐标 x 向右、y 向前（起点车头方向）；朝向 h 的单位向量是 (sin h, cos h)。
"""

from __future__ import annotations

import math
from dataclasses import dataclass


def wrap(deg: float) -> float:
    """角度归到 (-180, 180]。"""
    d = (deg + 180.0) % 360.0 - 180.0
    return 180.0 if d == -180.0 else d


@dataclass(frozen=True)
class FreeSpace:
    """各方向能走多远（米），方位相对车头。没测到的方向不在列表里（未知，不当作能走）。"""

    bearings: tuple[float, ...]
    free_m: tuple[float, ...]
    max_range: float = 2.0

    def items(self):
        return zip(self.bearings, self.free_m)

    def at(self, bearing: float) -> float | None:
        """最接近 bearing 的那个方向能走多远；离最近的测量方向超过 10° 算未知。"""
        best, gap = None, 10.0
        for b, d in self.items():
            g = abs(wrap(b - bearing))
            if g <= gap:
                best, gap = d, g
        return best

    def rotated(self, deg: float) -> FreeSpace:
        """换参照：方位都加上 deg（例如从车头坐标换到世界坐标）。"""
        return FreeSpace(tuple(wrap(b + deg) for b in self.bearings), self.free_m, self.max_range)


@dataclass(frozen=True)
class Pose:
    """推算的位姿（世界坐标）和不确定度（一倍标准差）。"""

    x: float = 0.0
    y: float = 0.0
    heading: float = 0.0
    sigma_xy: float = 0.0  # 米
    sigma_heading: float = 0.0  # 度

    def ahead(self, bearing: float, dist: float) -> tuple[float, float]:
        """从当前位置朝 heading + bearing 走 dist 米到达的点。"""
        h = math.radians(self.heading + bearing)
        return self.x + dist * math.sin(h), self.y + dist * math.cos(h)


@dataclass(frozen=True)
class Seen:
    """看一眼 / 扫一圈的结果：可走区域（相对车头）+ 目标（相对车头的方位，没看到为 None）。"""

    free: FreeSpace
    target: float | None = None
    target_close: bool = False  # 目标已经很近（交给靠近 / 到达判断）


def group_by_bearing(per_col, hfov: float, n: int, max_range: float) -> FreeSpace:
    """感知给的「每一列 (方位, 距离)」合并成 n 个等间隔方向，每个方向取最近的（保守）。"""
    step = hfov / (n - 1)
    out = []
    for k in range(n):
        b = -hfov / 2 + k * step
        ds = [d for cb, d in per_col if abs(cb - b) <= step / 2]
        out.append(min(ds) if ds else max_range)
    return FreeSpace(tuple(-hfov / 2 + k * step for k in range(n)), tuple(out), max_range)
