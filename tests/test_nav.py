"""导航各模块（D-026、NAVIGATION_PLAN）：每个模块单独测，最后在办公室模拟器里跑整套。"""

import math

from search_car.nav.area import Area
from search_car.nav.grid import CoverageGrid, GridConfig
from search_car.nav.local import LocalConfig, choose_heading, corridor
from search_car.nav.memory import LocalMemory
from search_car.nav.mission import Mission, MissionConfig
from search_car.nav.odometry import Odometry
from search_car.nav.sim import Disc, OfficeSim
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


def test_search_within_final_3x3m_area():
    """最终设定（2026-11-27）：以起点为中心 3 m × 3 m。基线 20/20 找到、中位 0.4 min、0 碰撞。"""
    found, bumps = 0, 0
    for seed in range(6):
        area = Area("square", 3.0)
        sim = OfficeSim(seed, area=area)
        r = Mission(sim, MissionConfig()).run()  # 默认就是 3 m × 3 m
        found += r.found
        bumps += sim.collisions
    assert MissionConfig().area == Area("square", 3.0)
    assert found >= 6 - 1, found
    assert bumps <= 2, bumps


def test_search_within_3m_in_office_simulator():
    """以起点为圆心半径 3 m（曾经的默认，最终改为 3 m × 3 m）。

    基线（20 个布局）：19/20 找到、中位 1.9 min、平均碰撞 0.15 次/轮；
    3 m × 3 m 正方形 20/20、中位 0.4 min。
    这里只跑 6 个布局，断言放宽，防止改坏。
    """
    area = Area("circle", 3.0)
    found, bumps, times = 0, 0, []
    for seed in range(6):
        sim = OfficeSim(seed, area=area)
        r = Mission(sim, MissionConfig(area=area)).run()
        found += r.found
        bumps += sim.collisions
        if r.found:
            times.append(r.seconds)
    assert found >= 5, found
    assert bumps / 6 <= 1.0, bumps
    assert sorted(times)[len(times) // 2] < 5 * 60


def test_area_is_declared_covered_when_target_is_absent():
    """范围里没有目标：把范围看完就结束（报「搜完了没找到」），不会在范围外乱跑到时间用完。"""
    area = Area("square", 3.0)
    sim = OfficeSim(1, area=area)
    sim.target = Disc(-50.0, -50.0, 0.15, "target")  # 挪到很远的地方
    r = Mission(sim, MissionConfig(area=area)).run()
    assert not r.found and r.covered
    # 位置越不确定离边界留得越多，边上的格子看得慢：判「搜完」约 12 min
    # （有目标时 20/20、最慢 4.5 min 找到）
    assert r.seconds < 15 * 60
    x, y = sim.to_start_frame(sim.x, sim.y)
    assert area.contains(x, y, margin=-0.6)  # 推算会漂，允许出界一点


def test_whole_room_search_in_office_simulator():
    """不限范围（area=None）的全屋搜索仍然可用。

    2026-11-27 基线（20 个布局）：15/20 找到、中位 7.0 min、平均碰撞 0.75 次/轮；这里只跑 6 个布局。
    """
    found, bumps = 0, 0
    for seed in range(6):
        sim = OfficeSim(seed)
        r = Mission(sim, MissionConfig(area=None)).run()
        found += r.found
        bumps += sim.collisions
    assert found >= 4, found
    assert bumps / 6 <= 2.0, bumps


def test_area_shapes():
    c, q = Area("circle", 3.0), Area.parse("square:3")
    assert c.contains(0, 2.9) and not c.contains(2.5, 2.5)
    assert q.contains(1.4, -1.4) and not q.contains(0, 1.6)
    assert abs(q.area_m2 - 9.0) < 1e-9


def test_floor_model_measures_distance_to_an_obstacle_base():
    """合成画面：灰地毯 + 白柜子（底边第 199 行）。

    地面几何：d = 摄像头高 × 焦距 / (行 − 地平线)。
    """
    import pytest

    np = pytest.importorskip("numpy")
    pytest.importorskip("cv2")
    from search_car.nav.floor import FloorModel

    rng = np.random.default_rng(0)
    img = np.clip(rng.normal(110, 8, (240, 320, 3)), 0, 255).astype("uint8")
    img[:120] = 200
    img[150:200, 100:140] = (240, 240, 240)
    fs = FloorModel().estimate(img)
    f = 160 / math.tan(math.radians(61.3 / 2))
    expect = 0.1 * f / (199 - 120)
    near = [(b, d) for b, d in fs.items() if d < 1.9]
    assert near and all(abs(d - expect) < 0.05 for _, d in near)
    assert all(-14 < b < -3 for b, _ in near)  # 柜子在第 100~140 列：方位约 −12° ~ −4°


def test_depth_rule_finds_the_base_of_an_upright_obstacle():
    """深度法的判断规则（不跑模型）：地面近度随行数线性增大，竖着的柜子面近度不变 → 柜子底边。"""
    import pytest

    np = pytest.importorskip("numpy")
    pytest.importorskip("cv2")
    from search_car.nav.depth import DepthModel

    hh, ww = 240, 320
    v = np.arange(hh, dtype=np.float32)[:, None]
    near = np.repeat(np.maximum(v - 120, 0) * 0.05, ww, axis=1)  # 平地：越往下越近
    base = 180  # 柜子底边在第 180 行，第 100~140 列；柜子面上近度都等于底边那一行
    near[130:base, 100:140] = (base - 120) * 0.05
    dm = DepthModel()
    dm.nearness = lambda frame: near
    fs = dm.estimate(np.zeros((hh, ww, 3), np.uint8))
    f = 160 / math.tan(math.radians(61.3 / 2))
    expect = 0.1 * f / (base - 1 - 120)
    hits = [(b, d) for b, d in fs.items() if d < fs.max_range - 0.01]
    assert hits and all(abs(d - expect) < 0.06 for _, d in hits), (expect, hits)
    assert all(-14 < b < -3 for b, _ in hits)


def test_walk_two_metres_avoiding_obstacles():
    """阶段 3（避障行驶，不找目标）：朝起点车头走 2 m，多数布局走出 1.5 m、几乎不碰。"""
    ok, bumps = 0, 0
    for seed in range(8):
        sim = OfficeSim(seed)
        m = Mission(sim, MissionConfig(area=None, budget_s=120))
        r = m.walk(2.0)
        assert not r.found  # 看到目标也不去靠近
        x, y = sim.to_start_frame(sim.x, sim.y)
        ok += math.hypot(x, y) >= 1.5
        bumps += sim.collisions
    assert ok >= 5, ok
    assert bumps <= 2, bumps


def test_plan_d_cruise_with_virtual_wall_stays_in_area():
    """方案 D（超声波避障 + 3×3 m 虚拟墙 + 画面不动就避障）：基线 20/20、中位 22 s、0 卡住、
    车中心从不出界；只靠超声波（方案 A）基线 16/20 卡住。这里跑 8 个，断言放宽。"""
    from search_car.nav.cruise import CruiseConfig, run_layout

    area = Area("square", 3.0)
    d = [run_layout(seed, CruiseConfig(tape=area, stall_avoid_s=1.5), area)[1] for seed in range(8)]
    assert sum(r.found_s is not None for r in d) >= 7
    assert all(r.stuck_s is None for r in d)
    assert max(r.max_outside_m for r in d) < 0.2
    a = [run_layout(seed, CruiseConfig(), area)[1] for seed in range(8)]
    assert sum(r.stuck_s is not None for r in a) >= 4  # 只靠超声波会顶在桌腿上（所以要兜底）
