"""选下一站：往「没看过又走得通」的方向去（frontier / 下一个最佳视角的简化版，不需要全局地图）。

候选方向 = 站点上扫一圈得到的每个方向；走的距离 = min(最远一站, 可走距离 − 余量)；
打分 = 到那里扫一圈能看到的新区域 − 回头路惩罚（那一格来过几次）。
"""

from __future__ import annotations

from dataclasses import dataclass

from .grid import CoverageGrid
from .types import FreeSpace, Pose


@dataclass(frozen=True)
class StationConfig:
    hop_max_m: float = 1.2  # 一站最远走多远
    hop_min_m: float = 0.4  # 太近的站没意义
    margin_m: float = 0.3  # 离障碍物留多远
    revisit_penalty: float = 2.0  # 每来过一次扣的分（单位同「新区域」，格子数）
    min_gain: float = 1.0  # 新区域少于这么多格就算没必要去


def next_station(
    grid: CoverageGrid,
    pose: Pose,
    fs: FreeSpace,
    cfg: StationConfig = StationConfig(),
    area=None,
) -> tuple[float, float] | None:
    """返回 (相对车头的方位, 距离)；哪儿都不值得去返回 None。area：下一站必须在搜索范围里。"""
    best, best_score = None, cfg.min_gain
    for b, d in fs.items():
        hop = min(cfg.hop_max_m, d - cfg.margin_m)
        if hop < cfg.hop_min_m:
            continue
        x, y = pose.ahead(b, hop)
        # 离边界留余量；自己位置越不确定留得越多（最多多留 0.4 m，否则漂大了范围里就没地方可去了）
        if area is not None and not area.contains(x, y, margin=0.2 + min(pose.sigma_xy, 0.4)):
            continue
        score = grid.unseen_near(x, y, grid.cfg.detect_range_m, area)
        score -= cfg.revisit_penalty * grid.visits.get(grid.cell(x, y), 0)
        if score > best_score:
            best, best_score = (b, hop), score
    return best
