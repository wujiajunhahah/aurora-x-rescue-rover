"""巡检状态机的仿真测试：随机起始朝向、转角误差、视场角误差、延迟、漏检和误检，以及靠近与到达。

这里检验的是「设计」能不能在不准的硬件上可靠扫到目标并停在目标前；真实参数仍需上车标定。
"""

import math
import random

import pytest

from search_car.patrol import Detection, Patrol, PatrolConfig, wrap

SPEED = 0.16  # 前进速度 m/s（示意）
FRONT = 0.135  # 超声波到人体表面的偏移：车头探出 + 人体半径（米）


class Sim:
    """简化的小车 + 摄像头 + 检测器 + 固件到达闸门。时间单位秒，角度单位度，距离单位米。"""

    def __init__(
        self,
        cfg,
        rng,
        target=True,
        rate_err=0.0,
        hfov_err=0.0,
        fp_rate=0.02,
        p_center=0.75,
        rot_flip=1,
        pan_flip=1,
    ):
        self.cfg, self.rng, self.rot_flip = cfg, rng, rot_flip  # rot_flip=-1：左右转接反了
        self.true_pan = cfg.pan_sign * pan_flip  # pan_flip=-1：配置里的舵机方向标反了
        self.t = 0.0
        self.yaw = rng.uniform(-180, 180)
        self.true_rate = cfg.rotate_deg_per_s * (1 + rate_err)
        self.true_hfov = cfg.hfov_deg * (1 + hfov_err)
        self.target = rng.uniform(-180, 180) if target else None
        self.dist = rng.uniform(1.0, 3.0)  # 到人的距离
        self.fp_rate, self.p_center = fp_rate, p_center
        self.segments = []  # (t0, t1, kind, rate)
        self.pending_servo = []  # (t_effective, angle)
        self.estopped = False
        self.next_frame = 0.0
        self.inflight = []  # (arrival_t, detections, sig)
        self.signals = []  # (t, pattern)
        self.armed_cm = 0
        self.arrived = False  # 固件到达锁定
        self.fw_arrival_events = 0

    # ---- Actuator ----
    def set_servo(self, angle):
        self.pending_servo.append((self.t + 0.03 + 0.12, angle))  # 指令延迟 + 舵机转动

    def rotate(self, direction, ms):
        if self.estopped:
            return False
        noise = self.rng.uniform(0.95, 1.05)  # 每次脉冲的随机误差
        t0 = self.t + 0.03
        w = self.rot_flip * direction * self.true_rate * noise
        self.segments.append((t0, t0 + ms / 1000, "rot", w))
        return True

    def forward(self, ms):
        if self.estopped:
            return False
        if self.arrived:
            return True  # 固件锁住了前进：指令被接受，但车不动
        t0 = self.t + 0.03
        t1 = t0 + ms / 1000
        if self.armed_cm and self.target is not None and self._facing_ok(t0):
            d0 = self._dist_at(t0)
            c = math.cos(math.radians(self._err_at(t0)))
            t_hit = t0 + (d0 - FRONT - self.armed_cm / 100) / (SPEED * c)
            if t_hit < t1:  # 固件：超声波到设定距离 → 停车并播放到达灯语
                t1 = max(t0, t_hit)
                self.arrived = True
                self.fw_arrival_events += 1
        self.segments.append((t0, t1, "fwd", SPEED))
        return True

    def stop(self):
        cut = self.t + 0.03  # 停车指令延迟后，进行中的动作被截断（固件立即停车）
        self.segments = [(t0, min(t1, max(t0, cut)), k, w) for t0, t1, k, w in self.segments]

    def signal(self, pattern):
        self.signals.append((self.t, pattern))

    def arm_arrival(self, cm):
        self.armed_cm = cm
        if cm == 0:
            self.arrived = False

    # ---- 世界 ----
    def _yaw_at(self, t):
        y = self.yaw
        for t0, t1, kind, w in self.segments:
            if kind == "rot" and t > t0:
                y += w * (min(t, t1) - t0)
        return y

    def _err_at(self, t):
        return wrap(self.target - self._yaw_at(t)) if self.target is not None else 180.0

    def _facing_ok(self, t):
        return abs(self._err_at(t)) < 15  # 超声波波束约 ±15°

    def _dist_at(self, t):
        d = self.dist
        for t0, t1, kind, v in self.segments:
            if kind == "fwd" and t > t0:
                d -= v * (min(t, t1) - t0) * math.cos(math.radians(self._err_at(t0)))
        return max(d, FRONT)

    def _servo_at(self, t):
        a = 90
        for te, ang in self.pending_servo:
            if te <= t:
                a = ang
        return a

    def _detect(self, t):
        dets = []
        if self.target is not None:
            view = self._yaw_at(t) + self.true_pan * (self._servo_at(t) - 90)
            rel = wrap(self.target - view)
            if abs(rel) < self.true_hfov / 2:
                p = self.p_center if abs(rel) < 0.4 * self.true_hfov else 0.45 * self.p_center
                d = self._dist_at(t)
                if d < 0.7:
                    p *= 0.4  # 太近：车上的低视角只拍到腿
                if self.moving(t):
                    p *= 0.3  # 运动模糊
                if self.rng.random() < p:
                    cx = 0.5 + rel / self.true_hfov + self.rng.gauss(0, 0.01)
                    w = min(0.95, 0.45 / (2 * d * math.tan(math.radians(self.true_hfov / 2))))
                    dets.append(Detection(cx, 0.5, w, 0.8, self.rng.uniform(0.5, 0.9)))
        if self.rng.random() < self.fp_rate:  # 偶发误检（海报、反光）
            dets.append(Detection(self.rng.random(), 0.5, 0.1, 0.3, self.rng.uniform(0.45, 0.6)))
        return dets

    def _sig(self, t):
        """画面签名：车动了就变（位置、朝向），静止时只有很小的噪声。"""
        n = lambda: self.rng.gauss(0, 0.002)  # noqa: E731
        return [self._dist_at(t) + n(), self._yaw_at(t) / 100 + n()]

    def moving(self, t):
        return any(t0 <= t <= t1 for t0, t1, _, _ in self.segments)

    def frames(self):
        """摄像头约 6.6 fps，拍摄后 0.15~0.3 s 到达电脑。"""
        while self.next_frame <= self.t:
            cap = self.next_frame
            arrival = cap + self.rng.uniform(0.15, 0.3)
            self.inflight.append((arrival, self._detect(cap), self._sig(cap)))
            self.next_frame += 0.15 * self.rng.uniform(0.85, 1.15)
        ready = [f for f in self.inflight if f[0] <= self.t]
        self.inflight = [f for f in self.inflight if f[0] > self.t]
        return ready

    def facing_error(self):
        return abs(wrap(self.target - self._yaw_at(self.t)))

    def sonar_cm(self):
        return (self._dist_at(self.t) - FRONT) * 100


def loop(sim, patrol, limit, on_tick=None):
    while sim.t < limit and patrol.active:
        for arrival, dets, sig in sim.frames():
            patrol.on_frame(arrival, dets, sig)
        patrol.step(sim.t)
        if on_tick:
            on_tick(sim, patrol)
        sim.t += 0.05


def run(
    seed,
    target=True,
    rate_err=None,
    hfov_err=None,
    limit=150.0,
    cfg=None,
    p_center=0.75,
    rot_flip=1,
    pan_flip=1,
):
    rng = random.Random(seed)
    cfg = cfg or PatrolConfig(approach=False)
    sim = Sim(
        cfg,
        rng,
        target=target,
        rate_err=rng.uniform(-0.2, 0.2) if rate_err is None else rate_err,
        hfov_err=rng.uniform(-0.1, 0.1) if hfov_err is None else hfov_err,
        p_center=p_center,
        rot_flip=rot_flip,
        pan_flip=pan_flip,
    )
    patrol = Patrol(sim, cfg)
    patrol.start(0.0)
    loop(sim, patrol, limit)
    return patrol, sim


# ---------------- 扫描与对准 ----------------
def test_finds_and_faces_target_from_random_start():
    n, locked, errors, times = 200, 0, [], []
    for seed in range(n):
        patrol, sim = run(seed)
        if patrol.s.result == "LOCKED":
            locked += 1
            errors.append(sim.facing_error())
            times.append(sim.t)
    rate = locked / n
    errors.sort()
    p90 = errors[int(0.9 * len(errors))]
    median = sorted(times)[len(times) // 2]
    print(f"\nlocked {rate:.1%}, facing error p90 {p90:.1f} deg, median time {median:.1f}s")
    assert rate >= 0.95
    assert p90 <= 12.0


def test_reports_not_found_and_terminates_without_target():
    for seed in range(20):
        patrol, sim = run(seed, target=False, limit=300.0)
        assert patrol.s.result == "NOT_FOUND", patrol.s.message
        assert sim.t < 150, "两圈之内应当结束"
        assert ("arrived" not in [p for _, p in sim.signals]) and sim.signals[-1][1] == "stopped"


def test_robust_to_large_rotation_error():
    """原地转动比标定值快或慢 30%：仍应扫到（靠视野重叠和视觉回看）。"""
    ok = sum(
        run(seed, rate_err=err)[0].s.result == "LOCKED" for seed in range(40) for err in (-0.3, 0.3)
    )
    assert ok / 80 >= 0.9


def test_estop_aborts_patrol():
    rng = random.Random(1)
    cfg = PatrolConfig()
    sim = Sim(cfg, rng, target=False)
    patrol = Patrol(sim, cfg)
    patrol.start(0.0)
    sim.estopped = True
    loop(sim, patrol, 60)
    assert patrol.s.result == "ABORTED"
    assert sim.signals[-1][1] == "stopped"


def test_user_stop_turns_lights_off():
    rng = random.Random(2)
    cfg = PatrolConfig()
    sim = Sim(cfg, rng)
    patrol = Patrol(sim, cfg)
    patrol.start(0.0)
    patrol.step(0.1)
    patrol.stop("user", by_user=True)
    assert not patrol.active and patrol.s.result == "ABORTED"
    assert sim.signals[0][1] == "search" and sim.signals[-1][1] == "off"


@pytest.mark.parametrize("viewpoints", [(35, 62, 90, 118, 145)])
def test_single_sector_covers_about_150_degrees(viewpoints):
    cfg = PatrolConfig(viewpoints=viewpoints)
    patrol = Patrol(Sim(cfg, random.Random(0), target=False), cfg)
    patrol.start(0.0)
    for vp in viewpoints:
        patrol.s.servo = vp
        patrol._mark_seen(2)
    seen = sum(1 for x in patrol.p if x < 0.2) * 360 / cfg.bins
    assert 135 <= seen <= 165


@pytest.mark.parametrize("p_center", [0.5, 0.35])
def test_weak_detector_is_fine_when_detect_prob_is_calibrated(p_center):
    """检测器弱时只要把实测的单帧检测率填进 detect_prob，每个视点会自动多看几帧。"""
    cfg = PatrolConfig(detect_prob=p_center, approach=False)
    ok = sum(
        run(s, cfg=cfg, p_center=p_center, limit=200)[0].s.result == "LOCKED" for s in range(60)
    )
    assert ok / 60 >= 0.9


# ---------------- 靠近与到达 ----------------
def test_approaches_and_stops_at_arrival_distance():
    cfg = PatrolConfig()  # approach=True，到达距离 40 cm
    n, arrived, final, times = 150, 0, [], []
    for seed in range(n):
        patrol, sim = run(seed, cfg=cfg, limit=240)
        names = [p for _, p in sim.signals]
        if patrol.s.result == "ARRIVED":
            arrived += 1
            final.append(sim.sonar_cm())
            times.append(sim.t)
            assert sim.arrived, "电脑判定到达时，固件闸门必须已经停住"
            assert names.count("arrived") == 1
            assert names.index("found") < names.index("approach") < names.index("arrived")
        else:
            assert "arrived" not in names
    final.sort()
    print(
        f"\narrived {arrived / n:.1%}, stop distance {final[0]:.0f}-{final[-1]:.0f} cm, "
        f"median time {sorted(times)[len(times) // 2]:.1f}s"
    )
    assert arrived / n >= 0.9
    assert 30 <= final[0] and final[-1] <= 41


def test_target_removed_during_approach_never_signals_arrival():
    """D-007：目标丢失导致的停车不能触发「到达」提示，并且要关闭到达闸门。"""
    cfg = PatrolConfig()
    for seed in range(30):
        rng = random.Random(seed)
        sim = Sim(cfg, rng)
        sim.dist = 2.5
        patrol = Patrol(sim, cfg)
        patrol.start(0.0)

        def remove_when_approaching(sim, patrol):
            if patrol.s.phase == "APPROACH" and sim.target is not None:
                sim.target = None  # 人走开了

        loop(sim, patrol, 200, remove_when_approaching)
        names = [p for _, p in sim.signals]
        assert "arrived" not in names
        assert patrol.s.result in ("NOT_FOUND", "ABORTED")
        assert sim.armed_cm == 0, "离开靠近阶段必须关闭到达闸门"


def test_no_approach_mode_stops_at_locked():
    patrol, sim = run(3, cfg=PatrolConfig(approach=False))
    assert patrol.s.result == "LOCKED" and sim.armed_cm == 0
    assert "approach" not in [p for _, p in sim.signals]


def test_camera_only_mode_never_moves_wheels():
    """--no-drive：只转舵机。正前方 ±70° 内的目标要找到并让摄像头对准；身后的目标报告没找到。"""
    found = in_front = 0
    for seed in range(120):
        patrol, sim = run(seed, cfg=PatrolConfig(drive=False, approach=False), limit=60)
        assert sim.segments == [], "只扫不走模式不能发任何车轮动作"
        assert patrol.s.result in ("LOCKED", "NOT_FOUND")
        rel = wrap(sim.target - sim.yaw)
        if abs(rel) < 70:
            in_front += 1
            if patrol.s.result == "LOCKED":
                found += 1
                view = sim.yaw + sim.true_pan * (sim._servo_at(sim.t) - 90)
                assert abs(wrap(sim.target - view)) < sim.true_hfov / 2  # 目标在画面里
        elif abs(rel) > 110:
            assert patrol.s.result == "NOT_FOUND"
    print(f"\ncamera-only: found {found}/{in_front} targets in front")
    assert found / in_front >= 0.9


def test_reversed_turn_direction_is_detected_and_corrected():
    """真车上左右转接反（或画面镜像）时：转向自检发现方向反了，纠正后照样对准。"""
    n, locked, fixed = 150, 0, 0
    for seed in range(n):
        patrol, sim = run(seed, rot_flip=-1)
        if patrol.s.result == "LOCKED":
            locked += 1
            assert sim.facing_error() <= 15
        fixed += any("reversed" in e for e in patrol.events)
    print(f"\nreversed wiring: locked {locked / n:.1%}, corrected in {fixed} runs")
    assert locked / n >= 0.9


def test_flickering_detector_still_confirms():
    """检测时有时无（单帧检出率 45%）：发现后停下耐心确认，不应该一直扫下去。"""
    n = 120
    locked = sum(run(seed, p_center=0.45)[0].s.result == "LOCKED" for seed in range(n))
    print(f"\nflickering detector: locked {locked / n:.1%}")
    assert locked / n >= 0.85


def test_uncalibrated_car_still_faces_target():
    """真车上什么都没标定对：转向接反、舵机方向标反、实际转速是配置的 2 倍。

    对准只靠画面偏移，仍要成功。
    """
    n, locked = 150, 0
    for seed in range(n):
        patrol, sim = run(seed, rot_flip=-1, pan_flip=-1, rate_err=1.0)
        if patrol.s.result == "LOCKED":
            locked += 1
            assert sim.facing_error() <= 15
    print(f"\nuncalibrated car: locked {locked / n:.1%}")
    assert locked / n >= 0.85


def test_target_seen_mid_turn_stops_the_turn():
    """目标在车身大步转向途中进入画面：立即刹车、舵机转过去确认，而不是把 120° 转完。"""
    n, interrupted, locked, overrun = 60, 0, 0, []
    for seed in range(n):
        cfg = PatrolConfig(approach=False)
        sim = Sim(cfg, random.Random(seed))
        sim.target = wrap(sim.yaw + 150)  # 第一个扇区（约 ±87°）看不到，第一次转身途中才进入画面
        patrol = Patrol(sim, cfg)
        patrol.start(0.0)
        loop(sim, patrol, 60.0)
        locked += patrol.s.result == "LOCKED"
        hit = next((e for e in patrol.events if "spotted while turning" in e), None)
        if hit:
            interrupted += 1
            t_hit = float(hit.split("s", 1)[0])
            # 发现之后 0.5 s 内车还转了多少（只该剩下停车指令的延迟）
            after = sum(
                abs(w) * max(0.0, min(t1, t_hit + 0.5) - max(t0, t_hit))
                for t0, t1, k, w in sim.segments
                if k == "rot"
            )
            overrun.append(after)
    worst = max(overrun) if overrun else 0.0
    print(f"\nmid-turn: interrupted {interrupted}/{n}, overrun {worst:.1f} deg, locked {locked}")
    assert interrupted / n >= 0.6
    assert worst <= 10.0, "发现目标后不应该继续大角度转动"
    assert locked / n >= 0.95


def test_keep_searching_never_gives_up():
    """演示模式：没有目标也一直找（扫完一圈重置覆盖图），直到用户按停止。"""
    patrol, sim = run(
        1, target=False, cfg=PatrolConfig(approach=False, keep_searching=True), limit=200
    )
    assert patrol.active and patrol.s.phase in ("SCAN", "CONFIRM", "TURN")
    assert sum("searching again" in e for e in patrol.events) >= 2
    patrol.stop("Stopped by user", by_user=True)
    assert patrol.s.result == "ABORTED"
