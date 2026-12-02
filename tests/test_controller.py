import pytest

from search_car.link import SERVO_MAX, SERVO_MIN, MotionController
from search_car.protocol import Motion


class FakeLink:
    def __init__(self):
        self.sent: list[str] = []

    def send(self, text: str) -> bool:
        self.sent.append(text)
        return True


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t

    def advance(self, dt):
        self.t += dt


@pytest.fixture
def rig():
    link, clock = FakeLink(), Clock()
    return MotionController(link, ttl=0.4, clock=clock, sleep=lambda _: None), link, clock


def test_hold_sends_once_then_stops_when_heartbeat_lapses(rig):
    ctl, link, clock = rig
    ctl.hold(Motion.FORWARD)
    ctl.step()
    ctl.step()
    assert link.sent.count("$1,0,0,0#") == 1  # 同一动作不重复发
    clock.advance(0.3)
    ctl.hold(Motion.FORWARD)  # 心跳刷新
    clock.advance(0.3)
    ctl.step()
    assert link.sent[-1] != "$7,0,0,0#"  # 距上次心跳 0.3 s < ttl，仍在动
    clock.advance(0.2)
    ctl.step()
    assert link.sent[-3:] == ["$7,0,0,0#"] * 3  # 超时后停车，且重复发 3 次


def test_release_stops(rig):
    ctl, link, _ = rig
    ctl.hold(Motion.ROTATE_LEFT)
    ctl.step()
    ctl.release()
    ctl.step()
    assert link.sent[-1] == "$7,0,0,0#"


def test_pulse_runs_for_duration_and_ignores_heartbeat(rig):
    ctl, link, clock = rig
    ctl.pulse(Motion.ROTATE_RIGHT, 250)
    ctl.step()
    assert link.sent == ["$6,250,0,0#"]  # 时长交给固件计时
    clock.advance(0.1)
    ctl.hold(Motion.FORWARD)  # 脉冲进行中，不允许被改写
    ctl.step()
    assert link.sent == ["$6,250,0,0#"]  # 脉冲不重发，否则会重置固件计时
    clock.advance(0.2)
    ctl.step()
    assert link.sent[-1] == "$7,0,0,0#"


def test_pulse_length_is_capped(rig):
    ctl, _, clock = rig
    ctl.pulse(Motion.FORWARD, 60_000)
    ctl.step()
    clock.advance(1.05)
    ctl.step()
    assert ctl.snapshot()["want"] == "STOP"


def test_estop_latches_until_reset(rig):
    ctl, link, _ = rig
    ctl.hold(Motion.FORWARD)
    ctl.step()
    ctl.estop()
    assert link.sent[-3:] == ["$7,0,0,0#"] * 3
    assert ctl.hold(Motion.FORWARD) is False
    assert ctl.pulse(Motion.FORWARD, 200) is False
    before = list(link.sent)
    ctl.step()
    assert link.sent == before
    ctl.reset()
    assert ctl.hold(Motion.FORWARD) is True


def test_servo_is_clamped_and_sent_on_change_only(rig):
    ctl, link, _ = rig
    assert ctl.set_servo(500) == SERVO_MAX
    assert ctl.set_servo(-5) == SERVO_MIN
    ctl.set_servo(120)
    ctl.step()
    ctl.step()
    assert link.sent.count("$B120#") == 1
    ctl.set_servo(90)  # 回到固件开机默认角度也要发出去
    ctl.step()
    assert link.sent[-1] == "$B090#"


def test_servo_command_that_did_not_arrive_is_resent_at_most_twice(rig):
    """真车 12-02：$B090# 没送到，舵机停在 127°，巡检把 90° 那个方向记成看过了。"""
    ctl, link, _ = rig
    fails = iter([False, True])
    link.send = lambda text: link.sent.append(text) or (next(fails) if text == "$B090#" else True)
    ctl.set_servo(127)
    ctl.step()
    ctl.set_servo(90)
    ctl.step()  # 没送到
    ctl.step()  # 重发，送到了
    ctl.step()
    assert link.sent.count("$B090#") == 2
    link.send = lambda text: link.sent.append(text) or text != "$B054#"  # 一直送不到
    ctl.set_servo(54)
    for _ in range(6):
        ctl.step()
    assert link.sent.count("$B054#") == 3  # 第一次 + 重发 2 次，不会一直占着发送通道


def test_hold_keepalive_resends_for_firmware_watchdog(rig):
    ctl, link, clock = rig
    for _ in range(6):  # 客户端心跳每 0.15 s 一次，持续 0.9 s
        ctl.hold(Motion.ROTATE_LEFT)
        ctl.step()
        clock.advance(0.15)
    assert link.sent.count("$5,0,0,0#") >= 3  # 约每 0.25 s 重发一次


def test_same_pulse_twice_is_sent_twice(rig):
    ctl, link, clock = rig
    ctl.pulse(Motion.ROTATE_LEFT, 100)
    ctl.step()
    clock.advance(0.12)
    ctl.step()  # 第一个脉冲结束 → 停车
    ctl.pulse(Motion.ROTATE_LEFT, 100)
    ctl.step()
    assert link.sent.count("$5,100,0,0#") == 2


def test_firmware_config_is_sent_periodically():
    link, clock = FakeLink(), Clock()
    ctl = MotionController(
        link, firmware_config=("$W600#", "$U15#"), clock=clock, sleep=lambda _: None
    )
    ctl.step()
    assert link.sent[:2] == ["$W600#", "$U15#"]
    clock.advance(1)
    ctl.step()
    assert link.sent.count("$W600#") == 1
    clock.advance(5)
    ctl.step()
    assert link.sent.count("$W600#") == 2


def test_route_warning_flags_proxy_tun(monkeypatch):
    """发往小车的流量走 utun（代理 TUN）时要报警；走 en0 时不报。"""
    import subprocess

    from search_car.server import route_warning

    class R:
        def __init__(self, iface):
            self.stdout = f"   route to: 192.168.4.1\n  interface: {iface}\n"

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: R("utun4"))
    assert "utun4" in route_warning("192.168.4.1")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: R("en0"))
    assert route_warning("192.168.4.1") == ""


def test_auto_calibration_on_simulator_measures_true_values():
    """模拟器里跑一遍真实的标定流程：视场角、转速接近模拟世界的真值，且不写真车配置。"""
    from pathlib import Path

    pytest.importorskip("cv2")  # CI 不装 OpenCV
    from search_car.server import App

    cfg_file = Path(__file__).resolve().parents[1] / "config" / "patrol.json"
    before = cfg_file.read_text() if cfg_file.exists() else None
    app = App("192.168.4.1", mock=True, detector="none")
    app.start()
    try:
        app._run_calibration()
    finally:
        app.close()
    r = app.calib["result"]
    assert app.calib["state"] == "done", app.calib
    assert abs(r["hfov_deg"] - 62) < 6
    assert "servo_center" not in r  # 前进测车头方向默认不做，舵机中心手动设
    import search_car.mock as mock

    assert abs(r["rotate_deg_per_s"] - mock.ROTATE_DEG_PER_S) < 0.05 * mock.ROTATE_DEG_PER_S
    assert r["pan_sign"] == 1 and r["rotate_sign"] == 1
    assert app.patrol_cfg.hfov_deg == r["hfov_deg"]  # 立即生效
    after = cfg_file.read_text() if cfg_file.exists() else None
    assert before == after, "模拟器的标定结果不能写进 config/patrol.json"


def test_backup_stop_never_cuts_a_late_pulse_short():
    """脉冲发送慢了 150 ms（WiFi 延迟/排队）。

    电脑补发的停车要从实际发出时刻算，不能截短固件的脉冲。
    """
    clock = Clock()

    class SlowLink(FakeLink):
        def send(self, text):
            clock.advance(0.15)  # 每条指令走 WiFi 要 150 ms
            return super().send(text)

    link = SlowLink()
    ctl = MotionController(link, ttl=0.4, clock=clock, sleep=lambda _: None)
    ctl.pulse(Motion.ROTATE_RIGHT, 250)
    ctl.step()  # 发出脉冲：时钟到 +0.15
    clock.advance(0.2)  # 离调用 pulse() 已 0.35 s，但离发出只 0.2 s
    ctl.step()
    assert link.sent == ["$6,250,0,0#"], "固件的 250 ms 还没走完，不能补发停车"
    clock.advance(0.11)
    ctl.step()
    assert link.sent[-1] == "$7,0,0,0#"


def test_calibration_blocks_patrol_when_wheels_are_lifted(monkeypatch):
    """轮子架空（模拟器里车身不转）：标定发现车没动，不能开始巡检，原因要能在界面上看到。"""
    pytest.importorskip("cv2")
    import search_car.mock as mock
    from search_car.server import App

    monkeypatch.setattr(mock, "ROTATE_DEG_PER_S", 0.0)
    app = App("192.168.4.1", mock=True, detector="none")
    app.start()
    try:
        app.calib["then_patrol"] = True  # 模拟「点 Start 触发的标定」
        app._run_calibration()
    finally:
        app.close()
    assert app.calib.get("blocked") and app.calib["state"] == "never"
    assert "did not turn" in app.calib["error"]
    assert not app.patrol.active


def test_slow_network_does_not_block_status_or_busy():
    """WiFi 卡住（每条指令 0.5 s）时，网页刷新状态、巡检查询 busy 不能被堵住。"""
    import threading
    import time

    class HangingLink(FakeLink):
        def send(self, text):
            time.sleep(0.5)
            return super().send(text)

    ctl = MotionController(HangingLink(), firmware_config=("$W600#", "$U15#", "$S0#"))
    worker = threading.Thread(target=ctl.step)  # 这一轮要连发 3 条配置，约 1.5 s
    worker.start()
    time.sleep(0.1)
    t0 = time.monotonic()
    ctl.snapshot()
    _ = ctl.busy
    ctl.set_servo(100)
    elapsed = time.monotonic() - t0
    worker.join()
    assert elapsed < 0.05, f"状态查询被网络发送堵了 {elapsed:.2f} s"


def test_calibration_finds_offset_servo_center():
    """舵机装偏了：摄像头正对车头时舵机其实是 65°，配置还是 90°。前进测扩展焦点要把中心找回来。"""
    pytest.importorskip("cv2")
    from search_car.server import App

    app = App("192.168.4.1", mock=True, detector="none")
    app.world.servo_center = 65
    app.calib_heading = True  # 默认关闭，这里专门测它
    app.start()
    try:
        app._run_calibration()
    finally:
        app.close()
    found = app.calib["result"].get("servo_center")
    assert found is not None and abs(found - 65) <= 4, app.calib
    assert app.patrol_cfg.servo_center == found  # 立即生效，扫描视点也跟着重排
    assert found in app.patrol_cfg.viewpoints


def test_cruise_sends_heartbeat_and_any_motion_or_release_ends_it(rig):
    """固件 v3 避障巡航：每 keepalive 发一次 $M75# 心跳；停车 / 运动 / 急停都退出巡航。"""
    ctl, link, clock = rig
    assert ctl.cruise(75)
    ctl.step()
    clock.advance(0.1)
    ctl.step()
    assert link.sent.count("$M75#") == 1  # 0.1 s < keepalive，不重发
    clock.advance(0.2)
    ctl.step()
    assert link.sent.count("$M75#") == 2
    ctl.release()
    ctl.step()
    assert ctl.cruise_speed == 0 and link.sent[-1] == "$7,0,0,0#"  # 真的发了停车
    n = len(link.sent)
    clock.advance(1.0)
    ctl.step()
    assert "$M75#" not in link.sent[n:]  # 停了就不再发心跳（固件 0.6 s 后自己也会停）
    ctl.cruise(75)
    ctl.pulse(Motion.ROTATE_LEFT, 200)
    assert ctl.cruise_speed == 0  # 巡检接管（脉冲）= 退出巡航
    ctl.cruise(75)
    ctl.estop()
    assert ctl.cruise_speed == 0 and not ctl.cruise(75)  # 急停锁存时不能开巡航


def _drives_forward(app, cruise) -> bool:
    """边发巡航心跳边看模拟车：有没有真的往前走（motion 1）。"""
    import time

    from search_car.protocol import Motion

    seen = set()
    for _ in range(12):
        cruise()
        time.sleep(0.1)
        seen.add(app.world.motion)
    app.ctl.release()
    return Motion.FORWARD in seen


def test_cruise_drives_even_if_an_earlier_arrival_left_the_firmware_locked():
    """真车 12-02 17:36：前一分钟旧巡检到达，固件留着到达锁定（只有 $A0# 才解）；
    接着的避障巡航每次想前进都被改成停车，避障测试 1/3。开巡航前要先解锁。"""
    pytest.importorskip("cv2")
    from search_car.server import App

    app = App("192.168.4.1", mock=True, detector="none")
    app.start()
    try:
        app.world.arrive_cm, app.world.arrived = 10, True  # 同一个控制台里上一轮到达
        app.patrol.armed = True
        assert _drives_forward(app, lambda: app.cruise(75))
        app.world.arrive_cm, app.world.arrived = 10, True  # 别的控制台留下的：这个控制台不知道
        app.patrol.armed = False
        assert _drives_forward(app, lambda: app.cruise(75))
    finally:
        app.close()


def test_console_start_clears_an_arrival_lock_left_in_the_firmware():
    """固件的到达锁定跨控制台留着：新控制台一启动就解锁，手动前进 / 走着找才走得动。"""
    pytest.importorskip("cv2")
    import time

    from search_car.server import App

    app = App("192.168.4.1", mock=True, detector="none")
    app.world.arrive_cm, app.world.arrived = 10, True
    app.start()
    try:
        deadline = time.monotonic() + 2
        while app.world.arrived and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not app.world.arrived and app.world.arrive_cm == 0
    finally:
        app.close()
