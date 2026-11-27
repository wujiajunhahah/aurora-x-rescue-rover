"""任务编排：站点式全屋搜索（D-026）。

到站 → 扫一圈（更新覆盖网格）→ 看到目标就靠近 → 没看到就选下一站 → 一步一步避障走过去 → 到站……
只通过 ``Robot`` 接口驱动：真车由适配器把它接到巡检（扫描、对准、靠近）和执行器上，模拟器直接实现。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Protocol

from .area import Area
from .grid import CoverageGrid, GridConfig
from .local import LocalConfig, choose_heading
from .memory import LocalMemory, MemoryConfig
from .odometry import Odometry, OdometryConfig
from .speed import SpeedConfig, Step, step_for
from .station import StationConfig, next_station
from .types import FreeSpace, wrap


@dataclass(frozen=True)
class Seen:
    """看一眼 / 扫一圈的结果：可走区域（相对车头）+ 目标（相对车头的方位，没看到为 None）。"""

    free: FreeSpace
    target: float | None = None
    target_close: bool = False  # 目标已经很近（交给靠近 / 到达判断）


class Robot(Protocol):
    def scan(self) -> Seen: ...  # 原地扫一圈（舵机 + 车身），可走区域覆盖 360°

    def look(self) -> Seen: ...  # 只看前方一眼

    def turn(self, deg: float) -> None: ...  # 原地转（顺时针为正）

    def forward(self, step: Step) -> bool: ...  # False：被拦下（固件急停 / 没走动）

    def backward(self, dist_m: float) -> None: ...  # 直线后退一小段

    def clock(self) -> float: ...  # 任务开始以来的秒数


@dataclass(frozen=True)
class MissionConfig:
    budget_s: float = 30 * 60
    area: Area | None = Area(
        "square", 3.0
    )  # 搜索范围：以起点为中心 3 m × 3 m（用户最终定）；None = 不限
    done_below: float = 0.15  # 范围里平均「没看过」低于它就算搜完
    repeat_when_done: bool = False  # 搜完没找到：True 清空覆盖重搜（演示用），False 结束
    approach_steps: int = 40
    lost_looks: int = 4  # 靠近时连续这么多眼没看到目标就回去搜索
    stuck_turn_deg: float = 45.0  # 前方全堵时原地转这么多再看
    bump_back_m: float = 0.1  # 被拦下后先退这么多
    bump_avoid_deg: float = 45.0  # 之后几步避开被拦方向两侧这么多度
    bump_memory_steps: int = 6
    hop_max_looks: int = 12  # 一站路上看这么多眼还没走完就放弃这一站（卡在窄缝里原地打转）
    grid: GridConfig = field(default_factory=GridConfig)
    local: LocalConfig = field(default_factory=LocalConfig)
    speed: SpeedConfig = field(default_factory=SpeedConfig)
    station: StationConfig = field(default_factory=StationConfig)
    odometry: OdometryConfig = field(default_factory=OdometryConfig)
    memory: MemoryConfig = field(default_factory=MemoryConfig)


@dataclass
class Result:
    found: bool = False
    seconds: float = 0.0
    stations: int = 0
    blocked_stops: int = 0  # 被固件急停拦下的次数
    covered: bool = False  # 范围已经搜完
    travelled_m: float = 0.0  # 推算的累计路程（后退也算）
    events: list[str] = field(default_factory=list)


class Mission:
    def __init__(self, robot: Robot, cfg: MissionConfig = MissionConfig()):
        self.robot, self.cfg = robot, cfg
        self.odo = Odometry(cfg.odometry)
        self.grid = CoverageGrid(cfg.grid)
        self.memory = LocalMemory(cfg.memory)
        self.result = Result()
        self._bumps: list[tuple[float, int]] = []  # (世界方位, 还记几步)
        self._seek = True  # False：看到目标也不理（只验收避障行驶）

    # ---------------- 主循环 ----------------
    def run(self) -> Result:
        r = self.result
        while self.robot.clock() < self.cfg.budget_s:
            r.stations += 1
            seen = self._observe(self.robot.scan())
            pose = self.odo.pose
            self.grid.visit(pose)
            self.grid.mark_view(pose, seen.free)
            if seen.target is not None and self._approach(seen.target):
                break
            area = self.cfg.area
            if area is not None and self.grid.remaining(area) < self.cfg.done_below:
                r.covered = True
                self._log("search area covered, target not found")
                if not self.cfg.repeat_when_done:
                    break
                self.grid = CoverageGrid(self.cfg.grid)
            hop = next_station(self.grid, pose, seen.free, self.cfg.station, area)
            if hop is None:
                hop = self._fallback_hop(seen)
            if self._drive(*hop):
                break
        r.seconds, r.travelled_m = self.robot.clock(), self.odo.travelled
        return r

    def walk(self, dist_m: float, tries: int = 6) -> Result:
        """阶段 3 验收：不找目标、不划范围，朝起点车头方向走 dist_m 米（每步避障，被拦就后退绕开）。

        每次 ``_drive`` 被拦或走不通就结束，所以按剩余路程重试几次；方向始终是起点车头方向。
        """
        r, goal0 = self.result, self.odo.pose.heading
        self._seek = False
        start = self.odo.travelled
        for _ in range(tries):
            left = dist_m - (self.odo.travelled - start)
            if left <= 0.05 or self.robot.clock() >= self.cfg.budget_s:
                break
            if self._drive(wrap(goal0 - self.odo.pose.heading), left):
                break
        r.seconds, r.travelled_m = self.robot.clock(), self.odo.travelled
        pose = self.odo.pose
        self._log(f"walk done: dead-reckoned at ({pose.x:+.2f}, {pose.y:+.2f}) m")
        return r

    def _fallback_hop(self, seen: Seen) -> tuple[float, float]:
        """附近都看过了：有范围就往范围中心走，没有就往最空的方向走，换个地方再扫。"""
        pose = self.odo.pose
        if self.cfg.area is not None and math.hypot(pose.x, pose.y) > 0.3:
            home = wrap(math.degrees(math.atan2(-pose.x, -pose.y)) - pose.heading)
            self._log(f"nothing new nearby, heading back toward the area center ({home:+.0f} deg)")
            return home, min(self.cfg.station.hop_max_m, math.hypot(pose.x, pose.y))
        b, d = max(seen.free.items(), key=lambda bd: bd[1], default=(180.0, 0.8))
        self._log(f"nothing new nearby, moving to open space at {b:+.0f} deg")
        return b, max(0.0, min(self.cfg.station.hop_max_m, d - 0.3))

    # ---------------- 行驶与靠近 ----------------
    def _turn(self, deg: float) -> None:
        if abs(deg) >= 1:
            self.robot.turn(deg)
            self.odo.rotate(deg)

    def _drive(self, bearing: float, hop: float) -> bool:
        """朝 bearing（相对车头）走 hop 米，每步避障；路上看到目标就去靠近。返回是否已找到。"""
        goal_world = wrap(self.odo.pose.heading + bearing)
        self._turn(bearing)
        start, looks = self.odo.travelled, 0
        while self.odo.travelled - start < hop and self.robot.clock() < self.cfg.budget_s:
            looks += 1
            if looks > self.cfg.hop_max_looks:
                self._log("no progress on this hop, picking another")
                return False
            seen = self._observe(self.robot.look())
            if seen.target is not None:
                return self._approach(seen.target)
            goal = wrap(goal_world - self.odo.pose.heading)
            pick = choose_heading(seen.free, goal, self.cfg.local, self._avoid(), self._near())
            if pick is None:
                self._turn(self.cfg.stuck_turn_deg if goal >= 0 else -self.cfg.stuck_turn_deg)
                continue
            area = self.cfg.area
            if area is not None and not area.contains(*self.odo.pose.ahead(pick[0], 0.3)):
                self._log("reached the edge of the search area")
                return False
            if not self._step(*pick):
                return False
        return False

    def _step(self, h: float, clear: float) -> bool:
        """朝 h 走一步（距离和速度由这个方向的通道长度决定）。返回是否走成了。"""
        self._turn(h)
        step = step_for(clear, self.cfg.speed)
        if step is None:
            return False
        self._age_bumps()
        if self.robot.forward(step):
            self.odo.forward(step.dist_m)
            return True
        # 被拦下：前面有画面没看到的东西（细腿、电线）。退一点，记住这个方向，之后几步绕开
        self.result.blocked_stops += 1
        self._log(f"blocked at {h:+.0f} deg, backing off")
        self._bumps.append((self.odo.pose.heading, self.cfg.bump_memory_steps))
        self.robot.backward(self.cfg.bump_back_m)
        self.odo.forward(-self.cfg.bump_back_m)
        return False

    def _observe(self, seen: Seen) -> Seen:
        """每看一眼都记进短期障碍物记忆（补摄像头两侧的盲区）。"""
        self.memory.forget(self.odo.travelled, self.odo.turned)
        self.memory.add(self.odo.pose, seen.free, self.odo.travelled, self.odo.turned)
        return seen if self._seek else replace(seen, target=None, target_close=False)

    def _near(self) -> tuple[tuple[float, float], ...]:
        return self.memory.near(self.odo.pose)

    def _avoid(self) -> tuple[tuple[float, float], ...]:
        """最近被拦过的方向（换算成相对车头）。"""
        h = self.odo.pose.heading
        return tuple((wrap(b - h), self.cfg.bump_avoid_deg) for b, _ in self._bumps)

    def _age_bumps(self) -> None:
        self._bumps = [(b, n - 1) for b, n in self._bumps if n > 1]

    def _approach(self, bearing: float) -> bool:
        """朝目标靠近（每步避障），到了返回 True；跟丢返回 False 回去搜索。"""
        self._log(f"target at {bearing:+.0f} deg, approaching")
        self._turn(bearing)
        target_world = self.odo.pose.heading  # 目标在世界坐标里的方向（推算）：绕障转开后靠它找回来
        misses = 0
        for _ in range(self.cfg.approach_steps):
            seen = self._observe(self.robot.look())
            if seen.target_close:
                self.result.found = True
                self._log("arrived at the target")
                return True
            if seen.target is None:
                misses += 1
                if misses >= self.cfg.lost_looks:
                    self._log("lost the target, back to searching")
                    return False
                back = wrap(target_world - self.odo.pose.heading)
                if abs(back) > 10:  # 绕障时转开了：先转回目标最后所在的方向再看
                    self._turn(back)
                continue
            misses = 0
            target_world = wrap(self.odo.pose.heading + seen.target)
            pick = choose_heading(
                seen.free, seen.target, self.cfg.local, self._avoid(), self._near()
            )
            if pick is None or not self._step(*pick):
                self._turn(seen.target)  # 走不了：至少保持对着目标，下一眼再试
        return False

    def _log(self, msg: str) -> None:
        self.result.events.append(f"{self.robot.clock():6.1f}s {msg}")
