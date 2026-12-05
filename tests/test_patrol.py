"""巡检状态机的仿真测试：随机起始朝向、转角误差、视场角误差、延迟、漏检和误检，以及靠近与到达。

这里检验的是「设计」能不能在不准的硬件上可靠扫到目标并停在目标前；真实参数仍需上车标定。
"""

import math
import random
from dataclasses import replace

import pytest

from search_car.compass import ViewSig
from search_car.patrol import Detection, Patrol, PatrolConfig, viewpoints_around, wrap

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
        servo_center=90,
        coast_deg=0.0,
    ):
        self.coast_deg = coast_deg  # 每次转动脉冲额外滑行的角度（麦轮惯性，和脉冲时长无关）
        # 四周墙面的一圈纹理（每 0.5° 一个样本）：视觉罗盘靠它测实际转角
        raw = [rng.random() for _ in range(720)]
        self.pano = [sum(raw[(i + k) % 720] for k in range(-3, 4)) / 7 for i in range(720)]
        self.servo_center = servo_center  # 摄像头真正正对车头时的舵机角度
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
        t1 = t0 + ms / 1000 + self.coast_deg / self.true_rate  # 滑行：多转一小段时间
        self.segments.append((t0, t1, "rot", w))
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
            view = self._yaw_at(t) + self.true_pan * (self._servo_at(t) - self.servo_center)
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
        """画面签名：缩略图（车动了就变）+ 亮度剖面（按真实视线方向从全景纹理里取 64 列）。"""
        n = lambda: self.rng.gauss(0, 0.002)  # noqa: E731
        small = (self._dist_at(t) + n(), self._yaw_at(t) / 100 + n())
        view = self._yaw_at(t) + self.true_pan * (self._servo_at(t) - self.servo_center)
        cols, dpc, prof = 64, self.true_hfov / 64, []
        for c in range(cols):
            x = ((view - self.true_hfov / 2 + (c + 0.5) * dpc) % 360) * 2
            i, f = int(x), x - int(x)
            prof.append(
                self.pano[i % 720] * (1 - f)
                + self.pano[(i + 1) % 720] * f
                + self.rng.gauss(0, 0.01)
            )
        return ViewSig(small, tuple(prof))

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


def test_not_found_at_one_spot_keeps_the_search_light():
    """找人偶的一个地方扫满一圈没找到（sweeps=1）：车接着去下一个地方，灯保持蓝色呼吸、不响。
    整轮没找到时由 roam.py 设琥珀色。"""
    for seed in range(5):
        cfg = PatrolConfig(approach=False)
        sim = Sim(cfg, random.Random(seed), target=False)
        patrol = Patrol(sim, cfg)
        patrol.start(0.0, sweeps=1)
        loop(sim, patrol, 300.0)
        assert patrol.s.result == "NOT_FOUND", patrol.s.message
        assert sim.signals[-1][1] == "search" and "stopped" not in [p for _, p in sim.signals]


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
    patrol._flush_marks()  # 覆盖先暂存，扇区收尾时才记
    seen = patrol.coverage.seen_deg()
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


def test_backs_off_before_rescanning_when_lost_during_approach():
    """靠近途中跟丢：设了 backoff_ms 就先后退一下（给原地转身留位置），没设就不退。"""
    for backoff in (0, 300):
        cfg = PatrolConfig(backoff_ms=backoff)
        sim = Sim(cfg, random.Random(3))
        sim.dist = 2.5
        backs: list[int] = []
        sim.backward = lambda ms: backs.append(ms) or True
        patrol = Patrol(sim, cfg)
        patrol.start(0.0)

        def remove_when_approaching(sim, patrol):
            if patrol.s.phase == "APPROACH" and sim.target is not None:
                sim.target = None

        loop(sim, patrol, 60, remove_when_approaching)
        assert backs == ([300] if backoff else [])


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
    """真车上转向接反、实际转速是配置的 2 倍：发现目标后的转向自检要纠正过来，仍要对准。

    舵机方向（pan_sign）由标定第一步测出（真车上稳定），这里不再翻转。
    """
    n, locked = 150, 0
    for seed in range(n):
        patrol, sim = run(seed, rot_flip=-1, rate_err=1.0)
        if patrol.s.result == "LOCKED":
            locked += 1
            assert sim.facing_error() <= 15
    print(f"\nuncalibrated car: locked {locked / n:.1%}")
    assert locked / n >= 0.85


def test_target_seen_mid_turn_stops_the_turn():
    """目标在车身大步转向途中进入画面：立即刹车、舵机转过去确认，而不是把 120° 转完。"""
    n, interrupted, locked, overrun = 60, 0, 0, []
    for seed in range(n):
        cfg = PatrolConfig(approach=False, rotate_deg_per_s=70)  # 转得慢，途中才来得及看到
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


def test_turn_check_does_not_fire_when_car_turns():
    """正常转动时转身验证不能误报（持续搜索 2 分钟，不应该被叫停）。"""
    for seed in range(20):
        cfg = PatrolConfig(approach=False, keep_searching=True)
        patrol, sim = run(seed, target=False, cfg=cfg, limit=120)
        assert patrol.active, patrol.events[-3:]
        assert not any("did not seem to turn" in e for e in patrol.events)


def test_turn_chunks_wait_for_the_previous_pulse():
    """真车上脉冲走 WiFi 会晚到：下一段转动必须等上一段真正做完再发，不能重叠。"""
    sent = []

    class SlowActuator:
        busy_until = 0.0

        def __init__(self):
            self.now = 0.0

        def busy(self):
            return self.now < self.busy_until

        def rotate(self, direction, ms):
            sent.append((self.now, ms))
            self.busy_until = self.now + 0.15 + ms / 1000  # 晚 150 ms 才开始
            return True

        def set_servo(self, angle):
            pass

        def stop(self):
            self.busy_until = 0.0

        def forward(self, ms):
            return True

        def signal(self, pattern):
            pass

        def arm_arrival(self, cm):
            pass

    act = SlowActuator()
    patrol = Patrol(act, PatrolConfig(rotate_deg_per_s=70))
    patrol.start(0.0)
    patrol.s.phase = "TURN"
    patrol._start_rotation(0.0, 120.0)  # 70°/s → 1714 ms，拆成 800 + 800 + 114
    t = 0.0
    while patrol._rot is not None and t < 5:
        t += 0.01
        act.now = t
        patrol.step(t)
    starts = [s for s, _ in sent]
    for (t0, ms), t1 in zip(sent, starts[1:]):
        assert t1 >= t0 + 0.15 + ms / 1000, "下一段在上一段做完之前就发了"
    assert [ms for _, ms in sent] == [800, 800, 114]


def test_offset_servo_center_still_faces_target():
    """舵机装偏了（摄像头正对车头时舵机是 65° 而不是 90°）。

    配置好 servo_center 后照样把车头对准目标。
    """
    n, errs = 100, []
    for seed in range(n):
        cfg = PatrolConfig(approach=False, servo_center=65, viewpoints=viewpoints_around(65))
        sim = Sim(cfg, random.Random(seed), servo_center=65)
        patrol = Patrol(sim, cfg)
        patrol.start(0.0)
        loop(sim, patrol, 150.0)
        if patrol.s.result == "LOCKED":
            errs.append(sim.facing_error())
    errs.sort()
    p90 = errs[int(0.9 * len(errs))]
    print(f"\noffset center: locked {len(errs)}/{n}, facing error p90 {p90:.1f} deg")
    assert len(errs) / n >= 0.95
    assert p90 <= 12


def test_fast_car_with_coasting_still_faces_target():
    """真车实测：实际转速约是配置的 3 倍，短脉冲还会额外滑行。

    对准时每转一次就更新转动模型（转速 + 滑行量），按控制台配置（持续搜索）照样对准。
    """
    n, locked, rates = 120, 0, []
    for seed in range(n):
        cfg = PatrolConfig(approach=False, keep_searching=True, rotate_deg_per_s=70)
        sim = Sim(cfg, random.Random(seed), rate_err=2.0)
        patrol = Patrol(sim, cfg)
        patrol.start(0.0)
        loop(sim, patrol, 150.0)
        if patrol.s.result == "LOCKED":
            locked += 1
            rates.append(patrol.turn.rate)
            assert sim.facing_error() <= 15
    rates.sort()
    median = rates[len(rates) // 2]
    print(f"\nfast car: locked {locked}/{n}, learned rate median {median:.0f} (true 210)")
    assert locked / n >= 0.95
    assert 170 <= median <= 250


def test_coasting_car_does_not_lose_target_while_aligning():
    """短脉冲额外滑行 8°：对准的允许误差随最小一步放大，不应来回过冲把目标转丢。"""
    lost = locked = 0
    for seed in range(120):
        cfg = PatrolConfig(approach=False, keep_searching=True, rotate_deg_per_s=70)
        sim2 = Sim(cfg, random.Random(seed), rate_err=2.0, coast_deg=8.0)
        p2 = Patrol(sim2, cfg)
        p2.start(0.0)
        loop(sim2, p2, 150.0)
        locked += p2.s.result == "LOCKED"
        lost += sum("lost while aligning" in e for e in p2.events)
    print(f"\ncoasting car: locked {locked}/120, lost while aligning {lost} times")
    assert locked >= 114
    assert lost <= 60


class _Recorder:
    """只记录动作的执行器（不模拟世界），用来逐帧喂检测结果。"""

    def __init__(self):
        self.moves = []

    def set_servo(self, angle):
        pass

    def rotate(self, direction, ms):
        self.moves.append(("rotate", ms))
        return True

    def forward(self, ms):
        self.moves.append(("forward", ms))
        return True

    def stop(self):
        pass

    def signal(self, pattern):
        pass

    def arm_arrival(self, cm):
        pass


def _mannequin_cfg():
    from search_car.targets import get_target

    return PatrolConfig(drive=True, **get_target("mannequin").patrol)


def _feed(patrol, t, det):
    patrol.on_frame(t, [det] if det else [])
    patrol.step(t + 0.01)


def test_close_centered_target_aligns_from_one_frame():
    """真车 20261126_190113：人偶就在正前方（框高 1.01），检测时有时无，凑不齐连续 2 帧被判丢失。"""
    act = _Recorder()
    patrol = Patrol(act, _mannequin_cfg())
    patrol.start(0.0)
    patrol._dir_known = True
    patrol._begin_align(0.0, 0.0)
    t = patrol.s.ready_at + 0.05
    _feed(patrol, t, Detection(0.5, 0.5, 0.4, 1.0, 0.3, "mannequin"))
    assert patrol.s.phase == "APPROACH"


def test_tall_target_creeps_forward_when_lost_up_close():
    """真车 20261126_190113：贴近人偶时框高 0.90、框宽只有 0.32。

    按框宽判断没进「很近」，检测一断就判丢失、全场重扫；按框高判断应盲走靠近，由超声波停车。
    """
    act = _Recorder()
    patrol = Patrol(act, _mannequin_cfg())
    patrol.start(0.0)
    patrol._aligned(0.0, "test")
    t = 1.0
    for _ in range(40):  # 等前进脉冲做完、画面变新鲜
        patrol.step(t)
        t += 0.05
    t = max(t, patrol.s.ready_at + 0.05)
    _feed(patrol, t, Detection(0.45, 0.5, 0.32, 0.90, 0.47, "mannequin"))
    for _ in range(40):
        t += 0.05
        patrol.step(t)
    t = max(t, patrol.s.ready_at + 0.05)
    _feed(patrol, t, None)  # 太近，检测不到
    assert patrol.s.phase == "APPROACH", patrol.events[-3:]
    assert "creeping" in patrol.s.message


def test_stale_frame_after_servo_move_is_ignored():
    """真车 20261126_190929：画面卡顿后成串到达，舵机转到 145° 后收到的是 65° 时拍的旧画面。

    旧画面（和挪舵机之前一样）不能算到新角度上；画面变了才算。
    """
    act = _Recorder()
    patrol = Patrol(act, _mannequin_cfg())
    patrol.start(0.0)
    before, after = ViewSig((0.2,) * 4), ViewSig((0.6,) * 4)
    patrol._sig_last = before
    patrol._move_servo(patrol.s.servo + 40)
    t = patrol.s.ready_at + 0.05
    seen = patrol.s.view_frames
    patrol.on_frame(t, [], before)  # 旧画面
    patrol.step(t + 0.01)
    assert patrol.s.view_frames == seen
    patrol.on_frame(t + 0.1, [], after)  # 新画面
    patrol.step(t + 0.11)
    assert patrol.s.view_frames == seen + 1


def test_confident_target_in_view_overrides_wrong_expectation():
    """预计目标还在画面外（+96°，其实是旧画面算错的），画面里却稳稳看到它在 +16°：以画面为准。

    旧做法（align_follow=0：对准时舵机回正）下的场景，这条逻辑两种做法都在用。"""
    act = _Recorder()
    patrol = Patrol(act, replace(_mannequin_cfg(), align_follow=0.0))
    patrol.start(0.0)
    patrol._dir_known = True
    patrol._begin_align(0.0, 96.0)
    for k in range(60):  # 等第一步转完
        patrol.step(0.05 * k)
    t = max(3.0, patrol.s.ready_at + 0.05)
    cx = 0.5 + 16 / patrol.cfg.hfov_deg
    _feed(patrol, t, Detection(cx, 0.5, 0.3, 0.9, 0.6, "mannequin"))
    assert any("not" in e and "as expected" in e for e in patrol.events), patrol.events[-3:]
    assert patrol.s.message.startswith("Target at +16 deg"), patrol.s.message  # 朝 +16° 转


def _approach_until_fresh(patrol, t):
    """把前进脉冲走完、等到下一帧算新鲜。"""
    for _ in range(40):
        t += 0.05
        patrol.step(t)
    return max(t, patrol.s.ready_at + 0.05)


def test_mannequin_arrives_visually_and_stops_wiggling_up_close():
    """真车 20261126_192742 第 2 轮：框高占满画面 10 多步，超声波测不到细腿没停车，
    框中心在 0.17~0.87 间乱跳，车来回修正 ±10~23°。
    现在：不再修正方向，框高连续 2 帧够了就直走 2 小步停车。
    """
    act = _Recorder()
    patrol = Patrol(act, _mannequin_cfg())
    patrol.start(0.0)
    patrol._aligned(0.0, "test")
    t = 0.0
    boxes = [(0.75, 0.88), (0.87, 0.97), (0.43, 1.0), (0.39, 1.0), (0.56, 0.95), (0.5, 0.98)]
    for cx, h in boxes:
        t = _approach_until_fresh(patrol, t)
        _feed(patrol, t, Detection(cx, 0.5, 0.5, h, 0.6, "mannequin"))
        if patrol.s.phase == "ARRIVED":
            break
    for _ in range(3):  # 最后两小步不看框
        if patrol.s.phase == "ARRIVED":
            break
        t = _approach_until_fresh(patrol, t)
        _feed(patrol, t, None)
    assert patrol.s.phase == "ARRIVED", patrol.events[-4:]
    turns = [m for m in act.moves if m[0] == "rotate"]
    assert len(turns) <= 1, act.moves  # 单帧乱跳不再来回扭（真车这一段修正了 9 次）
    assert any("fills" in e for e in patrol.events)


def _mannequin(cx, w, h, conf):
    return Detection(cx, 0.5, w, h, conf, "mannequin")


def _approach(cfg, boxes):
    """对准完开始靠近，每走完一步喂一帧（None = 没检到）；不在靠近了就停。返回巡检和每步前进 ms。"""
    act = _Recorder()
    patrol = Patrol(act, cfg)
    patrol.start(0.0)
    patrol._aligned(0.0, "test")
    t = 0.0
    for det in boxes:
        t = _approach_until_fresh(patrol, t)
        _feed(patrol, t, det)
        if patrol.s.phase != "APPROACH":
            break
    return patrol, [ms for kind, ms in act.moves if kind == "forward"]


def test_box_that_shrinks_up_close_does_not_make_the_car_charge():
    """真车 20261130_175406（复盘 rec_20261130_175411）：框高 0.94、1.00 之后近得检测不到，
    盲走两步；又来一个置信度 0.28、框高 0.53 的框，车按它改迈 600 ms 大步冲到人偶腿上，最后判跟丢。
    现在：很近之后突然小了一半的框当没看到，接着小步盲走，判到达。
    """
    boxes = [_mannequin(0.44, 0.34, 0.94, 0.60), _mannequin(0.39, 0.46, 1.00, 0.81), None, None]
    boxes += [_mannequin(0.66, 0.48, 0.53, 0.28)] + [None] * 6
    patrol, steps = _approach(_mannequin_cfg(), boxes)
    assert patrol.s.phase == "ARRIVED", patrol.events[-4:]
    assert steps[0] == 600 and max(steps[1:]) == 250, steps  # 看到很近之后只迈小步
    assert any("Ignored a box at 53%" in e for e in patrol.events)
    # 关掉这条判断（close_shrink=0）就是真车那样：改迈 600 ms，然后跟丢
    patrol, steps = _approach(replace(_mannequin_cfg(), close_shrink=0), boxes)
    assert 600 in steps[1:] and any("lost" in e for e in patrol.events), (steps, patrol.events)


def test_box_that_shrinks_a_little_up_close_is_still_used():
    """真车贴近后相邻两框缩得最多的正常一次：0.95 → 0.72（76%，置信度 0.74）。照常用。

    20261126_192742；其余 48 次贴近后的相邻两框都在 86% 以上。
    """
    boxes = [_mannequin(0.5, 0.4, 0.95, 0.70), _mannequin(0.5, 0.4, 0.72, 0.74)]
    patrol, steps = _approach(_mannequin_cfg(), boxes)
    assert steps == [600, 250, 400], steps  # 0.72 在 far_size 和 close_size 之间：中步
    assert not any("Ignored" in e for e in patrol.events)


def test_align_keeps_the_camera_on_a_side_target():
    """侧面 -55° 发现目标：对准时摄像头继续指着它（旧做法舵机回正，目标出画面跟丢）。"""
    cfg = PatrolConfig(drive=True, viewpoints=(35, 72, 108, 145), servo_center=72)
    patrol = Patrol(_Recorder(), cfg)
    patrol.start(0.0)
    patrol._dir_known = True
    patrol._begin_align(0.0, -55.0)
    # 第一步车身朝目标转 15°，舵机往回转一半：仍指向目标附近，而不是回到中心 72
    assert patrol.s.servo < 72 - 30, patrol.s.servo
    assert abs(patrol.s.servo - patrol._servo_for(-55.0 + 0.5 * 15)) <= 1


def test_out_of_view_target_turns_the_camera_before_the_body():
    """预计目标在画面外、舵机够得着：先转摄像头去看，不转车身（最小一个脉冲可能就有 30° 多）。"""
    cfg = PatrolConfig(drive=True, viewpoints=(35, 72, 108, 145), servo_center=72)
    act = _Recorder()
    patrol = Patrol(act, cfg)
    patrol.start(0.0)
    patrol._dir_known = True
    patrol.s.phase, patrol.s.align_steps, patrol.s.align_ok = "ALIGN", 1, 0
    patrol.target_rel = -40.0  # 预计在 -40°，摄像头却指着正前方
    patrol._move_servo(72)
    patrol.s.ready_at = 0.0
    moves = len(act.moves)
    patrol._on_align_frame(1.0, None, None)
    assert patrol.s.servo == patrol._servo_for(-40.0)
    assert len(act.moves) == moves, "不该转车身"


def test_scan_window_shifts_into_the_servo_limits():
    """真车 12-02：舵机中心 72、左右各 55° 算出 17°，舵机限位 35° 截掉了，巡检却按 17° 记方位。"""
    from search_car.patrol.config import scan_window

    assert scan_window(72, 55, 35, 145) == (35, 145)  # 整体挪进限位，宽度 110° 不变
    assert scan_window(90, 55, 35, 145) == (35, 145)
    assert scan_window(100, 30, 35, 145) == (70, 130)  # 够得着就不挪
    assert scan_window(72, 80, 35, 145) == (35, 145)  # 比限位还宽：取限位


def test_real_car_viewpoints_are_angles_the_servo_can_reach(tmp_path):
    from search_car.link import SERVO_MAX, SERVO_MIN
    from search_car.settings import load_patrol_config

    cal = tmp_path / "patrol.json"
    cal.write_text('{"servo_center": 72, "hfov_deg": 61.3, "rotate_sign": 1}')
    cfg = load_patrol_config("mannequin-cv", path=cal)
    assert cfg.viewpoints == (35, 72, 108, 145)
    assert all(SERVO_MIN <= v <= SERVO_MAX for v in cfg.viewpoints)


def test_simulator_route_ignores_the_real_car_calibration():
    """模拟器的路线和模拟控制台一样不读真车标定。

    12-02 真车转速改成 240°/s 后，演示导出里路线按 240、模拟控制台按默认 200，
    模拟车每次多转 20%，人偶看到 22 次一次都没确认。
    """
    from search_car.settings import load_patrol_config, load_roam_config

    sim = load_roam_config("mannequin-v4", calibrated=False)
    assert sim.rotate_deg_per_s == load_patrol_config("mannequin-v4", None).rotate_deg_per_s
    real = load_roam_config("mannequin-v4")
    assert real.rotate_deg_per_s == load_patrol_config("mannequin-v4").rotate_deg_per_s


def _handover(h):
    """对准完交给靠近：对准时最后一帧框高 h。返回巡检、动作记录、此刻。"""
    act = _Recorder()
    patrol = Patrol(act, _mannequin_cfg())
    patrol.start(0.0)
    patrol.last_det = _mannequin(0.5, 0.4, h, 0.8)
    patrol._aligned(0.0, "test")
    return patrol, act


def test_first_approach_step_follows_the_box_seen_while_aligning():
    """真车 12-02 11:38 第 1 轮：对准时框高 0.88（已过 close_size），
    第一步却按 last_size = 0 迈了 600 ms，一步冲到占满画面，再走最后几小步撞上人偶。
    """
    patrol, act = _handover(0.88)
    near = patrol.cfg.approach_ms[-1]
    assert [ms for kind, ms in act.moves if kind == "forward"] == [near]


def test_target_that_already_fills_the_frame_goes_straight_to_the_last_steps():
    """真车 12-02 11:38 第 2 轮：对准时框高 0.98~0.99，第一步 600 ms 冲过人偶、跟丢，扫了 40 s。"""
    patrol, act = _handover(0.98)
    t = 0.0
    for _ in range(4):  # 最后几小步不看框
        if patrol.s.phase != "APPROACH":
            break
        t = _approach_until_fresh(patrol, t)
        _feed(patrol, t, None)
    assert patrol.s.phase == "ARRIVED", patrol.events[-3:]
    steps = [ms for kind, ms in act.moves if kind == "forward"]
    assert steps == [patrol.cfg.approach_ms[-1]] * patrol.cfg.final_steps


def test_mannequin_takes_two_last_steps():
    """12-02 家里地板上最后 4 小步撞上人偶（第 3 步时腿已贴在画面边上），改回 2 步（D-047）。"""
    assert _mannequin_cfg().final_steps == 2


def test_sector_turn_uses_the_calibrated_rate_not_the_learned_one():
    """真车 12-02：对准时 60~90 ms 的小脉冲学出 184~322°/s，扫描「转 90°」跟着发成 416~490 ms
    （13:12 那轮多转到约 114°）。大转身只按标定（标定本来就是用大脉冲量的），小步照旧在线学。"""
    act = _Recorder()
    patrol = Patrol(act, PatrolConfig(rotate_deg_per_s=240.0, body_step_deg=90.0))
    patrol.start(0.0)
    patrol.turn.rate = 184.0  # 对准时学偏了
    patrol._turn_to_next_sector(0.0)
    assert [ms for kind, ms in act.moves if kind == "rotate"] == [375]
    act.moves.clear()
    patrol._start_rotation(1.0, 15.0)  # 对准小步：按学到的
    assert [ms for kind, ms in act.moves if kind == "rotate"] == [round(15 / 184 * 1000)]


def test_spot_scan_moves_on_after_losing_the_target_twice():
    """真车 12-02 15:00 走着找：一直追饮料箱上的字，跟丢会把这个地方的进度清零，永远扫不完。

    只扫一圈就换地方时（sweeps>0）跟丢 2 次就算扫完；原地找（sweeps=0）照旧一直找。
    """
    for sweeps, expect in ((1, "NOT_FOUND"), (0, "SCAN")):
        patrol = Patrol(_Recorder(), _mannequin_cfg())
        patrol.start(0.0, sweeps=sweeps)
        patrol._lost(1.0, "Target lost while aligning")
        assert patrol.s.phase == "SCAN"
        patrol._lost(2.0, "Target lost while approaching")
        assert patrol.s.phase == expect, (sweeps, patrol.s.message)
        if sweeps:
            assert patrol.s.message == "Lost it 2x here, moving on"


def _blocked(size, times):
    """靠近中连续 times 次「前进后画面不动」（被拦住），框高 size。返回巡检和动作。"""
    import numpy as np

    from search_car.vision import view_signature

    act = _Recorder()
    act.strafe = lambda d, ms: act.moves.append(("strafe", d * ms)) or True
    patrol = Patrol(act, _mannequin_cfg())
    patrol.start(0.0)
    patrol._aligned(0.0, "test")
    sig = view_signature(np.zeros((240, 320, 3), np.uint8))
    for k in range(times):
        if patrol.s.phase != "APPROACH":
            break
        patrol.last_size, patrol.target_rel = size, 5.0
        patrol._sig_ref, patrol.s.stall_check = sig, True
        patrol._on_approach_frame(1.0 + k, _mannequin(0.55, 0.15, size, 0.8), sig)
    return patrol, act


def test_blocked_far_from_the_target_sidesteps_instead_of_arriving():
    """D-053：靠近途中被拦住、人偶的框还小（障碍物挡在中间）：麦轮往人偶那侧横移，不判到达。
    原来一律判「停在设定距离、到达」（12-02 15:00 对着门上的阳光就是这样到达的）。"""
    patrol, act = _blocked(0.40, 2)
    assert ("strafe", 800) in act.moves and patrol.s.phase == "APPROACH"
    patrol, _ = _blocked(0.90, 2)  # 框已经够大：拦住车的就是人偶，照旧到达
    assert patrol.s.phase == "ARRIVED"
    patrol, act = _blocked(0.40, 10)  # 绕了 2 次还过不去：算跟丢，回去扫
    assert [m for m in act.moves if m[0] == "strafe"] == [("strafe", 800)] * 2
    assert patrol.s.phase == "SCAN" and any("could not get around" in e for e in patrol.events)
