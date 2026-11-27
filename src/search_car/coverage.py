"""覆盖图：360° 分成若干格，记录「目标仍可能在这个方向」的概率（纯 Python）。

每看一个方向 n 帧都没检到，就把视野内各格的概率乘以 (1 - 单帧检测率)^n。
所有格都低于阈值 = 这一圈看完了。概率高的格 = 还没看过的方向（转身途中刹车只为这些方向）。
"""

from __future__ import annotations


def wrap(deg: float) -> float:
    """角度归一到 [-180, 180)。"""
    return (deg + 180.0) % 360.0 - 180.0


class CoverageMap:
    def __init__(self, bins: int = 24):
        self.bins = bins
        self.p = [1.0] * bins

    @property
    def width(self) -> float:
        return 360.0 / self.bins

    def reset(self) -> None:
        self.p = [1.0] * self.bins

    def mark(self, center: float, half_width: float, keep: float) -> None:
        """方位 center ± half_width 内的格子概率乘以 keep。"""
        for i in range(self.bins):
            if abs(wrap((i + 0.5) * self.width - center)) <= half_width:
                self.p[i] *= keep

    def at(self, bearing: float) -> float:
        return self.p[int((bearing % 360) // self.width) % self.bins]

    def residual(self) -> float:
        return max(self.p)

    def seen_deg(self, below: float = 0.2) -> float:
        return sum(1 for x in self.p if x < below) * self.width
