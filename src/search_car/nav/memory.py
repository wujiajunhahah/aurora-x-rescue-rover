"""短期障碍物记忆（滚动局部地图）：补摄像头的盲区。

摄像头只看前方 ±30°，车头两侧 30 cm 内永远看不到；转过身后，刚才看到的障碍物也出了画面。
所以把最近看到的障碍物点按推算位姿存成世界坐标，判断通道时一起算进去。
推算会漂（前进偏航、转角误差 15%），所以只记最近的：走过 1.5 m 或累计转过 120° 之前看到的点就丢掉。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .types import FreeSpace, Pose, wrap


@dataclass(frozen=True)
class MemoryConfig:
    keep_travel_m: float = 1.5  # 走过这么远之前看到的点就丢掉（推算漂了，不再可信）
    keep_turn_deg: float = 120.0  # 累计转过这么多之前看到的点也丢掉（转角误差会把它们抹开）
    near_m: float = 1.0  # 只把离车这么近的点交给避障
    cell_m: float = 0.05  # 去重：同一个 5 cm 格只留一个点


class LocalMemory:
    def __init__(self, cfg: MemoryConfig = MemoryConfig()):
        self.cfg = cfg
        # 格 -> (x, y, 看到时的里程, 看到时的累计转角)
        self._pts: dict[tuple[int, int], tuple[float, float, float, float]] = {}

    def add(self, pose: Pose, fs: FreeSpace, travelled: float, turned: float) -> None:
        """记下这一眼看到的障碍物点（射线碰到东西的地方）。"""
        c = self.cfg.cell_m
        for b, d in fs.items():
            if d < fs.max_range:
                x, y = pose.ahead(b, d)
                self._pts[(math.floor(x / c), math.floor(y / c))] = (x, y, travelled, turned)

    def forget(self, travelled: float, turned: float) -> None:
        c = self.cfg
        self._pts = {
            k: p
            for k, p in self._pts.items()
            if travelled - p[2] <= c.keep_travel_m and turned - p[3] <= c.keep_turn_deg
        }

    def near(self, pose: Pose) -> tuple[tuple[float, float], ...]:
        """附近的障碍物点，换成 (相对车头的方位, 距离)。"""
        out = []
        for x, y, *_ in self._pts.values():
            dx, dy = x - pose.x, y - pose.y
            d = math.hypot(dx, dy)
            if d <= self.cfg.near_m:
                out.append((wrap(math.degrees(math.atan2(dx, dy)) - pose.heading), d))
        return tuple(out)
