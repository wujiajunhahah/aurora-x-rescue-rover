"""导航各模块（D-026、NAVIGATION_PLAN）：每个模块单独测，最后在办公室模拟器里跑整套。"""

import math

from search_car.nav.grid import CoverageGrid, GridConfig
from search_car.nav.local import LocalConfig, choose_heading, corridor
from search_car.nav.memory import LocalMemory
from search_car.nav.mission import Mission
from search_car.nav.odometry import Odometry
from search_car.nav.sim import OfficeSim
from search_car.nav.speed import SpeedConfig, safe_speed, step_for
from search_car.nav.station import next_station
from search_car.nav.types import FreeSpace, Pose


def open_view(dist=2.0, fov=60, n=31):
    bs = tuple(-fov / 2 + fov * k / (n - 1) for k in range(n))
    return FreeSpace(bs, (dist,) * n, 2.0)


def test_speed_slows_down_near_obstacles():
    cfg = SpeedConfig()
    assert safe_speed(cfg.margin_m) == 0.0
    assert safe_speed(0.5) < safe_speed(1.0) < safe_speed(2.0)
    far, near = step_for(2.0), step_for(0.35)  # 0.5 m 以上已经到速度上限 150
    assert far.speed > near.speed and far.dist_m >= near.dist_m
    assert step_for(cfg.margin_m + 0.02) is None  # 太近：别往前走了，原地转向找空隙


def test_corridor_sees_obstacles_beside_the_path():
    """正前方没东西，车身右边 10 cm、前方 0.5 m 有一根桌腿。

    只看中心线会擦到；按车宽算通道要看到它。
    """
    b = math.degrees(math.atan2(0.1, 0.5))
    fs = FreeSpace((0.0, b), (2.0, math.hypot(0.1, 0.5)), 2.0)
    assert corridor(fs, 0.0, 0.17) < 0.6
    assert corridor(fs, -30.0, 0.17) == 2.0


def test_choose_heading_goes_around_a_blocked_center():
    """正前方 0.3 m 有柱子（比最短通道还近）：要绕开，而且绕开的角度要够车身过去。

    用 ±90° 的宽视野（站点扫描时就是这样）；摄像头一眼只有 ±30°，这么近的柱子按车宽会挡住整个视野，
    任务层这时原地转 45° 再看。
    """
    fs = open_view(fov=180, n=61)
    blocked = tuple(0.3 if abs(b) < 5 else d for b, d in fs.items())
    pick = choose_heading(FreeSpace(fs.bearings, blocked, 2.0), goal=0.0)
    assert pick is not None and abs(pick[0]) >= 30 and pick[1] >= LocalConfig().need_m
    narrow = open_view()
    near = tuple(0.3 if abs(b) < 5 else d for b, d in narrow.items())
    assert choose_heading(FreeSpace(narrow.bearings, near, 2.0), 0.0) is None
    assert choose_heading(FreeSpace(narrow.bearings, (0.2,) * 31, 2.0), 0.0) is None


def test_choose_heading_respects_avoid_and_memory():
    fs = open_view()
    pick = choose_heading(fs, 0.0, avoid=((0.0, 45.0),))
    assert pick is None  # 视野全在 ±45° 里，都被避开了
    wall = tuple((b, 0.3) for b in range(-80, 81, 5))  # 记忆里左右前方都有东西
    assert choose_heading(fs, 0.0, extra=wall) is None


def test_odometry_uncertainty_grows_and_correction_shrinks_it():
    odo = Odometry()
    odo.rotate(90)
    odo.forward(1.0)
    p = odo.pose
    assert abs(p.heading - 90) < 1 and abs(p.x - 1.0) < 0.05 and abs(p.y) < 0.05
    assert p.sigma_heading > 15 and p.sigma_xy > 0.1
    after = odo.correct_heading(95.0, 2.0)
    assert after.sigma_heading < 3 and 92 < after.heading < 96


def test_grid_marks_seen_cells_and_blocked_cells():
    g = CoverageGrid(GridConfig(detect_range_m=1.5, detect_prob=0.8))
    fs = FreeSpace((0.0,), (1.0,), 2.0)  # 正前方 1 m 有墙
    g.mark_view(Pose(), fs)
    assert g.prob(0.0, 0.5) < 0.3  # 墙前看过
    assert g.prob(0.0, 1.8) == 1.0  # 墙后没看过
    assert g.cell(*Pose().ahead(0.0, 1.15)) in g.blocked


def test_drifted_pose_marks_coverage_weakly():
    """推算越不确定，记得越弱：漂了只是多看几眼，不会把没看过的地方当成看过。"""
    sure, unsure = CoverageGrid(), CoverageGrid()
    fs = FreeSpace((0.0,), (2.0,), 2.0)
    sure.mark_view(Pose(), fs)
    unsure.mark_view(Pose(sigma_xy=2.0), fs)
    assert sure.prob(0.0, 0.8) < unsure.prob(0.0, 0.8) < 1.0


def test_next_station_prefers_unseen_and_reachable():
    g = CoverageGrid()
    bs = tuple(range(-180, 180, 30))
    g.mark_view(Pose(), FreeSpace(bs, (2.0,) * len(bs), 2.0))
    for k in range(-3, 4):  # 左边一大片都看过、来过很多次
        g.visits[g.cell(-1.0, k * 0.3)] = 5
    free = tuple(0.3 if b == 0 else 2.0 for b in bs)  # 正前方走不通
    b, hop = next_station(g, Pose(), FreeSpace(bs, free, 2.0))
    assert b != 0 and hop >= 0.4
    assert not (-120 <= b <= -60)  # 不回左边
    assert next_station(g, Pose(), FreeSpace(bs, (0.3,) * len(bs), 2.0)) is None


def test_memory_remembers_only_recent_points():
    mem = LocalMemory()
    mem.add(Pose(), FreeSpace((90.0,), (0.3,), 2.0), travelled=0.0, turned=0.0)
    assert len(mem.near(Pose(heading=90.0))) == 1  # 转过身后仍记得刚才右边那根腿（现在在正前方）
    mem.forget(travelled=0.2, turned=200.0)
    assert mem.near(Pose()) == ()  # 转了太多，推算抹开了，丢掉


def test_whole_room_search_in_office_simulator():
    """随机办公室（桌腿、办公椅、活动柜、电线），30 分钟预算：大多数能找到，碰撞少。

    2026-11-27 基线（20 个布局）：15/20 找到、中位 7.0 min、平均碰撞 0.75 次/轮；
    这里只跑 6 个布局，断言放宽，防止改坏。
    """
    found, bumps, times = 0, 0, []
    for seed in range(6):
        sim = OfficeSim(seed)
        r = Mission(sim).run()
        found += r.found
        bumps += sim.collisions
        if r.found:
            times.append(r.seconds)
    assert found >= 4, found
    assert bumps / 6 <= 2.0, bumps
    assert max(times) < 30 * 60
