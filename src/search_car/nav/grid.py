"""覆盖网格：哪里看过、哪里走不通（世界坐标，推算位姿下）。

每格存「目标还可能在这里」的概率（初始 1）。在某个位姿看过一个方向，视线经过的格子（到障碍物为止、
不超过检测距离）按检测率降低概率。推算位姿越不确定，记得越弱：漂了只是多看几眼，
不会把没看过的地方当成看过（D-026）。网格稀疏存储，房间多大不用预先知道。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .types import FreeSpace, Pose


@dataclass(frozen=True)
class GridConfig:
    cell_m: float = 0.3
    detect_range_m: float = 1.5  # 能看到目标的最远距离
    detect_prob: float = 0.7  # 看一眼能检出的概率
    ray_step_deg: float = 3.0


class CoverageGrid:
    def __init__(self, cfg: GridConfig = GridConfig()):
        self.cfg = cfg
        self.p: dict[tuple[int, int], float] = {}
        self.blocked: set[tuple[int, int]] = set()
        self.visits: dict[tuple[int, int], int] = {}

    def cell(self, x: float, y: float) -> tuple[int, int]:
        return math.floor(x / self.cfg.cell_m), math.floor(y / self.cfg.cell_m)

    def prob(self, x: float, y: float) -> float:
        return self.p.get(self.cell(x, y), 1.0)

    def visit(self, pose: Pose) -> None:
        c = self.cell(pose.x, pose.y)
        self.visits[c] = self.visits.get(c, 0) + 1

    def mark_view(self, pose: Pose, fs: FreeSpace) -> None:
        """在 pose 处看到了 fs（方位相对车头）。

        视线扫过的格子降低概率，碰到障碍的格子记为走不通。
        """
        cfg = self.cfg
        trust = 1.0 / (1.0 + pose.sigma_xy / cfg.cell_m)  # 越不确定越不信
        keep = 1.0 - cfg.detect_prob * trust
        seen: set[tuple[int, int]] = set()
        for b, d in fs.items():
            reach = min(d, cfg.detect_range_m)
            n = max(1, int(reach / (cfg.cell_m / 2)))
            for k in range(1, n + 1):
                seen.add(self.cell(*pose.ahead(b, reach * k / n)))
            if d < fs.max_range and d < cfg.detect_range_m:
                self.blocked.add(self.cell(*pose.ahead(b, d + cfg.cell_m / 2)))
        for c in seen:
            self.p[c] = self.p.get(c, 1.0) * keep

    def unseen_near(self, x: float, y: float, radius: float, area=None) -> float:
        """(x, y) 周围 radius 内「还没看过」的概率之和：到那里扫一圈大概能看到多少新东西。

        area：只算搜索范围里面的格子（范围外的没必要看）。
        """
        r = math.ceil(radius / self.cfg.cell_m)
        ci, cj = self.cell(x, y)
        total = 0.0
        for i in range(ci - r, ci + r + 1):
            for j in range(cj - r, cj + r + 1):
                cx, cy = (i + 0.5) * self.cfg.cell_m, (j + 0.5) * self.cfg.cell_m
                if math.hypot(cx - x, cy - y) > radius or (i, j) in self.blocked:
                    continue
                if area is None or area.contains(cx, cy):
                    total += self.p.get((i, j), 1.0)
        return total

    def remaining(self, area) -> float:
        """搜索范围里平均还剩多少「没看过」（0 = 全看过，1 = 一眼没看）；走不通的格子不算。"""
        c, n = self.cfg.cell_m, math.ceil(area.size_m / self.cfg.cell_m) + 1
        cells = [
            (i, j)
            for i in range(-n, n + 1)
            for j in range(-n, n + 1)
            if area.contains((i + 0.5) * c, (j + 0.5) * c) and (i, j) not in self.blocked
        ]
        return sum(self.p.get(k, 1.0) for k in cells) / max(len(cells), 1)
