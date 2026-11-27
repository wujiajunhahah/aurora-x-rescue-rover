"""位姿推算：没有编码器和 IMU，按「指令 × 运动模型」累加，同时累加不确定度。

转动误差和转角成正比（真车：转速估计偏 15%~50%）；前进时麦轮会偏航（真车两次测出 +20°、−26°，
D-026 阶段 1 要实测每米平均偏多少），偏航不确定度随路程增长；位置不确定度随路程和朝向误差增长。
有可靠的视觉测量时用 ``correct_heading`` 纠正。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

from .types import Pose, wrap


@dataclass(frozen=True)
class OdometryConfig:
    turn_err: float = 0.2  # 转角相对误差（1σ）
    drift_deg_per_m: float = 0.0  # 前进时的平均偏航（实测后填，推算时扣掉）
    drift_sigma_deg_per_m: float = 10.0  # 前进偏航的不确定度（1σ / 米）
    dist_err: float = 0.15  # 前进距离相对误差（1σ）


class Odometry:
    def __init__(self, cfg: OdometryConfig = OdometryConfig(), pose: Pose = Pose()):
        self.cfg, self.pose = cfg, pose
        self.travelled = 0.0  # 累计走过的路程（米，后退也算）
        self.turned = 0.0  # 累计转过的角度（度，绝对值）

    def rotate(self, deg: float) -> Pose:
        p, c = self.pose, self.cfg
        sh = math.hypot(p.sigma_heading, c.turn_err * abs(deg))
        self.turned += abs(deg)
        self.pose = replace(p, heading=wrap(p.heading + deg), sigma_heading=sh)
        return self.pose

    def forward(self, dist: float) -> Pose:
        p, c = self.pose, self.cfg
        x, y = p.ahead(c.drift_deg_per_m * dist / 2, dist)  # 偏航一路积累：取中点朝向
        sh = math.hypot(p.sigma_heading, c.drift_sigma_deg_per_m * dist)
        lateral = dist * math.sin(math.radians(sh))  # 朝向误差带来的横向误差
        sxy = math.sqrt(p.sigma_xy**2 + (c.dist_err * dist) ** 2 + lateral**2)
        self.pose = Pose(x, y, wrap(p.heading + c.drift_deg_per_m * dist), sxy, sh)
        self.travelled += abs(dist)
        return self.pose

    def correct_heading(self, measured: float, sigma: float) -> Pose:
        """用一次视觉测量（世界朝向 measured，误差 sigma 度）纠正朝向：按方差加权平均。"""
        p = self.pose
        if sigma <= 0 or p.sigma_heading <= 0:
            return p
        w = p.sigma_heading**2 / (p.sigma_heading**2 + sigma**2)
        h = wrap(p.heading + w * wrap(measured - p.heading))
        self.pose = replace(p, heading=h, sigma_heading=math.sqrt((1 - w) * p.sigma_heading**2))
        return self.pose
