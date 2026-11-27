"""搜索范围：只在起点附近划定的一块区域里找（2026-11-27 用户最终定：以起点为中心 3 m × 3 m）。

范围定义在推算坐标里（起点为原点，y 朝起点车头方向）：
- circle：以起点为圆心、半径 size 米；
- square：以起点为中心、边长 size 米、和起点车头对齐的正方形。
推算会漂，所以离边界留一点余量；范围小，漂移也小（走得少）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Area:
    kind: str = "square"  # square（默认，3 m × 3 m）/ circle
    size_m: float = 3.0

    def contains(self, x: float, y: float, margin: float = 0.0) -> bool:
        if self.kind == "circle":
            return math.hypot(x, y) <= self.size_m - margin
        half = self.size_m / 2 - margin
        return abs(x) <= half and abs(y) <= half

    @property
    def area_m2(self) -> float:
        return math.pi * self.size_m**2 if self.kind == "circle" else self.size_m**2

    @classmethod
    def parse(cls, text: str) -> Area:
        """'circle:3' / 'square:3'。"""
        kind, _, size = text.partition(":")
        if kind not in ("circle", "square"):
            raise ValueError(f"area should be circle:<m> or square:<m>, got {text!r}")
        return cls(kind, float(size or 3.0))
