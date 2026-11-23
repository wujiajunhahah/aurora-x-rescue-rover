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
