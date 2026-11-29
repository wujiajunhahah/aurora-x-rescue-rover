"""避障巡航（最简方案，2026-11-27）在办公室模拟器里的复刻，和固件 v3 ``updateCruise`` 同一套逻辑。

只用车头超声波：直走 → 前方 < 20 cm → 后退 → 左转 45° 测距 → 右转 90° 测距 → 转向更空的一边
（两边都 < 20 cm 就掉头）→ 继续直走。电脑只看画面：看到目标就算找到（之后交给巡检对准靠近）。
模拟器里的毛病照旧：超声波只听得到一部分细桌腿（每段直行抽一次），麦轮直行偏航，转角误差。
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from .area import Area
from .sim import ROBOT_R, SONAR, Disc, OfficeSim
from .types import wrap


@dataclass(frozen=True)
class CruiseConfig:
    avoid_cm: float = 20.0  # 固件 CRUISE_AVOID_CM
    probe_deg: float = 45.0  # 固件 CRUISE_PROBE_MS（210 ms × 213°/s）
    back_m: float = 0.05  # 固件 CRUISE_BACK_MS（300 ms × 0.17 m/s）
    settle_s: float = 0.15
    speed_m_s: float = 0.17
    turn_deg_s: float = 213.0
    sonar_cone_deg: float = 15.0
    sonar_max_m: float = 2.0
    detect_every_s: float = 0.5  # 电脑每这么久检测一帧
    budget_s: float = 300.0
    fence: Area | None = None  # 固件按指令推算位置，快出范围就转回中心（None = 不管范围）
    fence_margin_m: float = 0.2
    tape: Area | None = (
        None  # 虚拟墙：地上沿这个正方形贴一圈胶带（宽 5 cm），车底三路巡线红外看到就避开
    )
    tape_detect_prob: float = 0.95  # 传感器压上胶带时认出来的概率（胶带和地毯的对比度，待真车测）
    tape_turn_deg: tuple[float, float] = (100.0, 160.0)  # 看到胶带后转多少（随机，往没压线的一侧）
    stall_avoid_s: float | None = (
        None  # 电脑发现画面这么久不动 → 让固件按「前方有障碍」处理（None = 不做）
    )
    dt: float = 0.06  # 固件每 60 ms 测一次距离


@dataclass
class CruiseResult:
    found_s: float | None = None
    stuck_s: float | None = None  # 撞上超声波听不到的东西，车顶着不动
    avoids: int = 0
    collisions: int = 0
    max_from_start_m: float = 0.0
    max_outside_m: float = 0.0  # 实际离开 3×3 m 范围最远多少
    fence_turns: int = 0
    tape_hits: int = 0
    tape_missed: int = 0
    track: list = field(default_factory=list)  # [(t, x, y, h)]
    events: list = field(default_factory=list)  # [(t, 文字)]


class CruiseSim:
    def __init__(self, sim: OfficeSim, cfg: CruiseConfig = CruiseConfig()):
        self.s, self.cfg, self.rng = sim, cfg, sim.rng
        self.t = 0.0
        self.r = CruiseResult()
        self._next_detect = 0.0
        self._heard: list = []
        self._drift = 0.0
        self._on_tape = [False, False, False]
        self.est = [0.0, 0.0, 0.0]  # 固件推算的位置（起点坐标系：起点为原点、y 朝起点车头）

    # ---------------- 传感器 ----------------
    def _new_leg(self) -> None:
        """每段直行重新抽：这段路上超声波听得到哪些东西、麦轮往哪边偏。"""
        self._heard = [
            o for o in self.s.obs if o.kind != "cable" and self.rng.random() < SONAR[o.kind]
        ]
        self._drift = self.rng.gauss(0, self.s.cfg.drift_deg_per_m)

    def sonar_m(self) -> float:
        """超声波：从车头沿正前方 ±15° 的 7 条射线，打到（这段路听得到的）东西的最近距离。

        射线和墙面夹角太斜（入射偏离法线 > 60°）时回波反射走了，听不到（真超声波也这样）。
        """
        s, c = self.s, self.cfg
        best = c.sonar_max_m
        ox, oy = s.x, s.y
        for k in range(7):
            a = math.radians(s.h - c.sonar_cone_deg + k * c.sonar_cone_deg / 3)
            dx, dy = math.sin(a), math.cos(a)
            for o in self._heard:
                hit = _ray_hit(o, ox, oy, dx, dy, best + ROBOT_R)
                if hit is not None and hit - ROBOT_R < best:
                    best = max(0.0, hit - ROBOT_R)
        return best

    def _detect(self) -> None:
        if self.t < self._next_detect or self.r.found_s is not None:
            return
        self._next_detect = self.t + self.cfg.detect_every_s
        target, _ = self.s._target_seen(self.s.cfg.fov_deg / 2)
        if target is not None:
            self.r.found_s = self.t
            self._log(f"camera sees the target at {target:+.0f} deg")

    # ---------------- 动作（按时间步推进，边走边记轨迹、边检测） ----------------
    def _tick(self, dt: float) -> None:
        self.t += dt
        s = self.s
        self.r.track.append((round(self.t, 2), round(s.x, 3), round(s.y, 3), round(s.h, 1)))
        sx, sy, _ = s.start
        self.r.max_from_start_m = max(self.r.max_from_start_m, math.hypot(s.x - sx, s.y - sy))
        area = self.cfg.fence or self.cfg.tape
        if area is not None:
            rx, ry = s.to_start_frame(s.x, s.y)
            out = max(abs(rx), abs(ry)) - area.size_m / 2
            self.r.max_outside_m = max(self.r.max_outside_m, out)
        self._detect()

    def _move(self, dist: float) -> bool:
        """直行一小段；撞上返回 False（车顶着不动）。固件推算照样按指令累加（它不知道卡住了）。"""
        e = self.est
        e[0] += dist * math.sin(math.radians(e[2]))
        e[1] += dist * math.cos(math.radians(e[2]))
        s = self.s
        h = math.radians(s.h)
        nx, ny = s.x + dist * math.sin(h), s.y + dist * math.cos(h)
        hit = next((o for o in s.obs if o.kind != "cable" and o.dist(nx, ny) < ROBOT_R), None)
        if hit is not None:
            self._hit = hit.kind
            return False
        s.x, s.y = nx, ny
        s.h = wrap(s.h + self._drift * abs(dist))
        return True

    def _rotate(self, deg: float) -> None:
        self.est[2] = wrap(self.est[2] + deg)
        actual = deg * (1 + self.rng.gauss(0, self.s.cfg.turn_err))
        n = max(1, int(abs(actual) / self.cfg.turn_deg_s / self.cfg.dt))
        for _ in range(n):
            self.s.h = wrap(self.s.h + actual / n)
            self._tick(abs(actual) / self.cfg.turn_deg_s / n)
        self._tick(self.cfg.settle_s)

    def _back(self) -> None:
        n = max(1, int(self.cfg.back_m / (self.cfg.speed_m_s * self.cfg.dt)))
        for _ in range(n):
            if not self._move(-self.cfg.back_m / n):
                break
            self._tick(self.cfg.dt)

    def _tape_seen(self) -> list[int]:
        """车底三路红外（车头前 10 cm，左中右间距 3.5 cm）里，这一刻刚压上胶带、并且认出来的。"""
        s, tape = self.s, self.cfg.tape
        h = math.radians(s.h)
        half, seen = tape.size_m / 2, []
        for k, lat in enumerate((-0.035, 0.0, 0.035)):
            wx = s.x + 0.10 * math.sin(h) + lat * math.cos(h)
            wy = s.y + 0.10 * math.cos(h) - lat * math.sin(h)
            rx, ry = s.to_start_frame(wx, wy)
            on = abs(max(abs(rx), abs(ry)) - half) <= 0.025
            if on and not self._on_tape[k]:
                if self.rng.random() < self.cfg.tape_detect_prob:
                    seen.append(k)
                else:
                    self.r.tape_missed += 1
            self._on_tape[k] = on
        return seen

    def _log(self, msg: str) -> None:
        self.r.events.append((round(self.t, 1), msg))

    # ---------------- 主循环（= 固件 updateCruise） ----------------
    def run(self) -> CruiseResult:
        c, r = self.cfg, self.r
        self._new_leg()
        stalled = 0.0
        while self.t < c.budget_s and r.found_s is None:
            forced = c.stall_avoid_s is not None and stalled >= c.stall_avoid_s
            if forced:
                self._log(f"picture frozen {stalled:.1f} s: computer tells the firmware to avoid")
                stalled = 0.0
            ex, ey, eh = self.est
            if c.fence is not None and not c.fence.contains(ex, ey, c.fence_margin_m):
                home = wrap(math.degrees(math.atan2(-ex, -ey)) - eh)
                if abs(home) > 60:  # 车头还朝外：转向范围中心（带一点随机，免得来回走同一条线）
                    r.fence_turns += 1
                    self._log(
                        f"estimated ({ex:+.1f}, {ey:+.1f}) m at the fence: turn {home:+.0f} deg"
                    )
                    self._rotate(wrap(home + self.rng.uniform(-30, 30)))
                    self._new_leg()
                    continue
            if c.tape is not None:
                seen = self._tape_seen()
                if seen:
                    r.tape_hits += 1
                    lo, hi = c.tape_turn_deg
                    side = 1 if seen == [0] else -1 if seen == [2] else self.rng.choice((-1, 1))
                    name = {1: "right", -1: "left"}[side]
                    self._log(f"floor sensor {'LMR'[seen[0]]} sees the tape: back, turn {name}")
                    self._back()
                    self._rotate(side * self.rng.uniform(lo, hi))
                    self._new_leg()
                    continue
            if forced or self.sonar_m() * 100 < c.avoid_cm:
                r.avoids += 1
                self._back()
                self._rotate(-c.probe_deg)
                left = self.sonar_m()
                self._rotate(2 * c.probe_deg)
                right = self.sonar_m()
                if left * 100 < c.avoid_cm and right * 100 < c.avoid_cm:
                    self._rotate(3 * c.probe_deg)
                    self._log(f"blocked both ways (L {left:.2f} m, R {right:.2f} m): U-turn")
                elif left > right:
                    self._rotate(-2 * c.probe_deg)
                    self._log(f"obstacle ahead: left {left:.2f} m > right {right:.2f} m, go left")
                else:
                    self._log(f"obstacle ahead: right {right:.2f} m >= left {left:.2f} m, go right")
                self._new_leg()
                continue
            if self._move(c.speed_m_s * c.dt):
                stalled = 0.0
            else:
                if stalled == 0.0:
                    r.collisions += 1
                    self._log(f"bumped into a {self._hit} the ultrasonic did not hear")
                stalled += c.dt
                if stalled >= 3.0:  # 固件不知道自己卡住了：一直顶着
                    r.stuck_s = self.t
                    self._log("stuck pushing against it (firmware cannot tell)")
                    break
            self._tick(c.dt)
        return r


def run_layout(
    seed: int, cfg: CruiseConfig = CruiseConfig(), area=None
) -> tuple[OfficeSim, CruiseResult]:
    sim = OfficeSim(seed, area=area)
    sim.rng = random.Random(seed * 7919 + 1)
    return sim, CruiseSim(sim, cfg).run()


def _ray_hit(o, ox: float, oy: float, dx: float, dy: float, far: float) -> float | None:
    """射线 (ox, oy) + t·(dx, dy) 第一次碰到障碍物的 t；太斜的平面回波丢失返回 None。"""
    if isinstance(o, Disc):
        fx, fy = ox - o.x, oy - o.y
        b = fx * dx + fy * dy
        q = b * b - (fx * fx + fy * fy - o.r * o.r)
        if q < 0:
            return None
        t = -b - math.sqrt(q)
        return t if 0 <= t <= far else None
    t0, t1, normal = 0.0, far, None
    for lo, hi, p, d, axis in ((o.x0, o.x1, ox, dx, "x"), (o.y0, o.y1, oy, dy, "y")):
        if abs(d) < 1e-9:
            if p < lo or p > hi:
                return None
            continue
        a, b = (lo - p) / d, (hi - p) / d
        if a > b:
            a, b = b, a
        if a > t0:
            t0, normal = a, axis
        t1 = min(t1, b)
        if t0 > t1:
            return None
    if normal is None:  # 起点在盒子里
        return 0.0
    cos_inc = abs(dx if normal == "x" else dy)
    small = min(o.x1 - o.x0, o.y1 - o.y0) < 0.1  # 细腿、窄东西：圆柱一样散射，不挑角度
    return t0 if small or cos_inc >= 0.5 else None
