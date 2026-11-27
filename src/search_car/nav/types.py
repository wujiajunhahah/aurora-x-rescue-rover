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
