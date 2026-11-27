"""办公室模拟器：实现 ``mission.Robot``，用来在上车前测全屋搜索的用时和碰撞（D-026）。

按 2026-11-27 的场地照片建：10 m × 10 m，几组办公桌（灰色细腿，车能从桌下过）、五星脚办公椅、
白色活动柜、地上的电线。把真车测到或估计的毛病都放进来：
- 感知：细桌腿和电线经常看不见（地面颜色分割分不出灰腿，概率可调）；可走距离最远 2 m；
- 检测：看到人偶最远 1.5 m、视野 61°、要无遮挡、单眼检出率 0.7；
- 运动：转角误差 15%、前进距离误差 10%、麦轮前进偏航每米 8°（1σ）；
- 安全：固件超声波只看正前方 ±15°，细腿有一半测不到；
- 时间：扫一圈 15 s、看一眼 0.5 s、转 200°/s + 0.3 s、前进按速度算 + 0.1 s。
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from .mission import Seen
from .speed import SpeedConfig, Step
from .types import FreeSpace, wrap

ROBOT_R = 0.12
SEE = {"wall": 1.0, "cabinet": 1.0, "chair": 0.95, "leg": 0.5, "cable": 0.6}  # 每一眼看见的概率
SONAR = {"wall": 0.95, "cabinet": 0.95, "chair": 0.8, "leg": 0.4, "cable": 0.0}  # 超声波测到的概率
OCCLUDES = {"wall", "cabinet", "chair"}  # 会挡住视线（细腿、电线不挡）


@dataclass(frozen=True)
class Box:
    x0: float
    y0: float
    x1: float
    y1: float
    kind: str

    def dist(self, x: float, y: float) -> float:
        dx = max(self.x0 - x, 0.0, x - self.x1)
        dy = max(self.y0 - y, 0.0, y - self.y1)
        return math.hypot(dx, dy)


@dataclass(frozen=True)
class Disc:
    x: float
    y: float
    r: float
    kind: str

    def dist(self, x: float, y: float) -> float:
        return max(0.0, math.hypot(x - self.x, y - self.y) - self.r)


@dataclass
class SimConfig:
    room: float = 10.0
    fov_deg: float = 61.0
    look_rays: int = 31  # 每 2° 一条：真车的可走区域来自画面每一列，本来就是密的
    scan_rays: int = 48
    max_range: float = 2.0
    detect_m: float = 1.5
    detect_prob: float = 0.7
    close_m: float = 0.35  # 离人偶表面这么近算到达
    turn_err: float = 0.15
    dist_err: float = 0.10
    drift_deg_per_m: float = 8.0
    see: dict = field(default_factory=lambda: dict(SEE))
    scan_s: float = 15.0
    look_s: float = 0.5


def office(rng: random.Random, room: float = 10.0) -> list:
    """随机办公室：四面墙 + 3 组桌岛（每组 2×3 张桌，桌腿 + 椅子 + 活动柜）+ 几根电线。"""
    obs: list = [
        Box(-1, -1, room + 1, 0, "wall"),
        Box(-1, room, room + 1, room + 1, "wall"),
        Box(-1, 0, 0, room, "wall"),
        Box(room, 0, room + 1, room, "wall"),
    ]
    for k in range(3):
        ox = 1.0 + rng.uniform(0, 1.2)
        oy = 1.5 + k * 2.9 + rng.uniform(-0.3, 0.3)
        for row in range(2):
            for col in range(3):
                x0, y0 = ox + col * 1.4, oy + row * 0.7
                for lx, ly in ((x0, y0), (x0 + 1.35, y0), (x0, y0 + 0.65), (x0 + 1.35, y0 + 0.65)):
                    obs.append(Box(lx, ly, lx + 0.05, ly + 0.05, "leg"))
                cy = oy - 0.45 if row == 0 else oy + 1.85
                if rng.random() < 0.8:
                    obs.append(Disc(x0 + 0.7 + rng.uniform(-0.3, 0.3), cy, 0.32, "chair"))
                if rng.random() < 0.4:
                    cx = x0 + rng.uniform(0.2, 0.9)
                    obs.append(Box(cx, y0 + 0.1, cx + 0.4, y0 + 0.6, "cabinet"))
        if rng.random() < 0.7:
            cx = ox + rng.uniform(0, 3)
            obs.append(Box(cx, oy + 0.65, cx + 1.0, oy + 0.68, "cable"))
    return obs


class OfficeSim:
    def __init__(
        self,
        seed: int,
        cfg: SimConfig | None = None,
        speed: SpeedConfig = SpeedConfig(),
        area=None,
    ):
        self.rng = random.Random(seed)
        self.cfg, self.speed = cfg or SimConfig(), speed
        self.obs = office(self.rng, self.cfg.room)
        self.x, self.y = self._free_spot(0.3)
        self.h = self.rng.uniform(-180, 180)
        self.start = (self.x, self.y, self.h)
        tx, ty = self._target_spot(area)
        self.target = Disc(tx, ty, 0.15, "target")
        self.t = 0.0
        self.collisions = 0
        self.cable_hits = 0

    # ---------------- 世界 ----------------
    def to_start_frame(self, x: float, y: float) -> tuple[float, float]:
        """世界坐标 → 起点坐标（推算用的坐标系：起点为原点，y 朝起点车头）。"""
        sx, sy, sh = self.start
        dx, dy, h = x - sx, y - sy, math.radians(sh)
        return dx * math.cos(h) - dy * math.sin(h), dx * math.sin(h) + dy * math.cos(h)

    def _target_spot(self, area) -> tuple[float, float]:
        """目标放在搜索范围里（不限范围时放在离起点 2 m 外的任意空地）。"""
        if area is None:
            return self._free_spot(0.3, far_from=(self.x, self.y))
        for _ in range(5000):
            x, y = self._free_spot(0.3)
            rx, ry = self.to_start_frame(x, y)
            if area.contains(rx, ry, margin=0.2) and math.hypot(rx, ry) > 0.6:
                return x, y
        raise RuntimeError("no free spot for the target inside the area")

    def _free_spot(self, clearance: float, far_from=None) -> tuple[float, float]:
        for _ in range(5000):
            x = self.rng.uniform(0.4, self.cfg.room - 0.4)
            y = self.rng.uniform(0.4, self.cfg.room - 0.4)
            if all(o.dist(x, y) > clearance for o in self.obs) and (
                far_from is None or math.hypot(x - far_from[0], y - far_from[1]) > 2.0
            ):
                return x, y
        raise RuntimeError("no free spot")

    def _ray(self, bearing_world: float, visible, solid_only=False) -> float:
        h = math.radians(bearing_world)
        sx, sy = math.sin(h), math.cos(h)
        d = 0.0
        while d < self.cfg.max_range:
            px, py = self.x + d * sx, self.y + d * sy
            for o in visible:
                if (not solid_only or o.kind in OCCLUDES) and o.dist(px, py) <= 0.01:
                    return d
            d += 0.04
        return self.cfg.max_range

    def _visible_obstacles(self):
        near = [o for o in self.obs if o.dist(self.x, self.y) < self.cfg.max_range + 0.5]
        return [o for o in near if self.rng.random() < self.cfg.see[o.kind]] + [self.target]

    def _free(self, rel_bearings) -> FreeSpace:
        vis = self._visible_obstacles()
        rays = tuple(
            self._ray(self.h + b, vis) for b in rel_bearings
        )  # 从车中心量；车宽由避障层考虑
        return FreeSpace(tuple(rel_bearings), rays, self.cfg.max_range)

    def _target_seen(self, half_fov: float) -> tuple[float | None, bool]:
        dx, dy = self.target.x - self.x, self.target.y - self.y
        dist = math.hypot(dx, dy)
        rel = wrap(math.degrees(math.atan2(dx, dy)) - self.h)
        if dist > self.cfg.detect_m or abs(rel) > half_fov:
            return None, False
        wall_hit = self._ray(self.h + rel, self.obs, solid_only=True)
        if wall_hit < dist - self.target.r - 0.05 or self.rng.random() > self.cfg.detect_prob:
            return None, False
        return rel, dist - self.target.r <= self.cfg.close_m

    # ---------------- Robot 接口 ----------------
    def scan(self) -> Seen:
        self.t += self.cfg.scan_s
        n = self.cfg.scan_rays
        free = self._free([wrap(360 * k / n) for k in range(n)])
        target, close = self._target_seen(180.0)
        return Seen(free, target, close)

    def look(self) -> Seen:
        self.t += self.cfg.look_s
        n, fov = self.cfg.look_rays, self.cfg.fov_deg
        free = self._free([-fov / 2 + fov * k / (n - 1) for k in range(n)])
        target, close = self._target_seen(fov / 2)
        return Seen(free, target, close)

    def turn(self, deg: float) -> None:
        self.h = wrap(self.h + deg * (1 + self.rng.gauss(0, self.cfg.turn_err)))
        self.t += abs(deg) / 200 + 0.3

    def forward(self, step: Step) -> bool:
        v = step.speed * self.speed.m_per_s_per_unit
        dist = step.dist_m * (1 + self.rng.gauss(0, self.cfg.dist_err))
        drift = self.rng.gauss(0, self.cfg.drift_deg_per_m) * dist
        self.t += dist / max(v, 1e-3) + 0.1
        n = max(1, int(dist / 0.02))
        sonar = [o for o in self.obs if o.kind != "cable" and self.rng.random() < SONAR[o.kind]]
        for _ in range(n):
            h = math.radians(self.h)
            nx, ny = self.x + dist / n * math.sin(h), self.y + dist / n * math.cos(h)
            if self._sonar_stop(nx, ny, sonar):
                return False
            hit = next((o for o in self.obs if o.dist(nx, ny) < ROBOT_R), None)
            if hit is not None and hit.kind != "cable":
                self.collisions += 1
                return False
            if hit is not None:
                self.cable_hits += 1
            self.x, self.y = nx, ny
            self.h = wrap(self.h + drift / n)
        return True

    def backward(self, dist_m: float) -> None:
        h = math.radians(self.h)
        n = max(1, int(dist_m / 0.02))
        self.t += dist_m / (75 * self.speed.m_per_s_per_unit) + 0.1
        for _ in range(n):
            nx, ny = self.x - dist_m / n * math.sin(h), self.y - dist_m / n * math.cos(h)
            hit = next((o for o in self.obs if o.dist(nx, ny) < ROBOT_R), None)
            if hit is not None and hit.kind != "cable":
                return  # 后面也有东西：停
            self.x, self.y = nx, ny

    def _sonar_stop(self, x: float, y: float, heard) -> bool:
        """固件超声波：正前方 ±15°、15 cm 内有东西就急停。

        heard：这次前进超声波测得到的障碍物（进来前已经按概率抽好）。
        """
        for o in heard:
            if o.dist(x, y) - ROBOT_R < 0.15:
                if isinstance(o, Disc):
                    px, py = o.x, o.y
                else:  # 盒子上离车最近的点
                    px, py = min(max(x, o.x0), o.x1), min(max(y, o.y0), o.y1)
                rel = wrap(math.degrees(math.atan2(px - x, py - y)) - self.h)
                if abs(rel) <= 15:
                    return True
        return False

    def clock(self) -> float:
        return self.t
