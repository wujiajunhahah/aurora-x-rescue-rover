import pytest

from search_car.protocol import (
    Light,
    Motion,
    encode_arrival,
    encode_avoid_now,
    encode_cruise,
    encode_estop_distance,
    encode_light,
    encode_motion,
    encode_report,
    encode_servo,
    encode_sound,
    encode_wall,
    encode_watchdog,
)


@pytest.mark.parametrize(
    ("motion", "expected"),
    [
        (Motion.FORWARD, "$1,0,0,0#"),
        (Motion.BACKWARD, "$2,0,0,0#"),
        (Motion.STRAFE_LEFT, "$3,0,0,0#"),
        (Motion.STRAFE_RIGHT, "$4,0,0,0#"),
        (Motion.ROTATE_LEFT, "$5,0,0,0#"),
        (Motion.ROTATE_RIGHT, "$6,0,0,0#"),
        (Motion.STOP, "$7,0,0,0#"),
    ],
)
def test_encode_motion(motion, expected):
    assert encode_motion(motion) == expected


def test_encode_motion_rejects_unknown_code():
    with pytest.raises(ValueError):
        encode_motion(9)


@pytest.mark.parametrize(("angle", "expected"), [(0, "$B000#"), (90, "$B090#"), (180, "$B180#")])
def test_encode_servo(angle, expected):
    assert encode_servo(angle) == expected


@pytest.mark.parametrize("angle", [-1, 181])
def test_encode_servo_out_of_range(angle):
    with pytest.raises(ValueError):
        encode_servo(angle)


def test_encode_pulse_and_speed():
    assert encode_motion(Motion.ROTATE_LEFT, ms=250) == "$5,250,0,0#"
    assert encode_motion(Motion.FORWARD, ms=300, speed=60) == "$1,300,60,0#"
    with pytest.raises(ValueError):
        encode_motion(Motion.FORWARD, ms=1500)
    with pytest.raises(ValueError):
        encode_motion(Motion.FORWARD, speed=300)


def test_encode_firmware_settings():
    assert encode_watchdog(600) == "$W600#"
    assert encode_estop_distance(15) == "$U15#"
    with pytest.raises(ValueError):
        encode_watchdog(-1)


def test_encode_signals():
    assert encode_light(Light.ARRIVED) == "$L4#"
    assert encode_light(Light.OFF) == "$L0#"
    assert encode_sound(False) == "$S0#"
    assert encode_sound(True) == "$S1#"  # 默认最小音量
    assert encode_sound(True, 7) == "$S7#"
    assert encode_sound(True, 99) == "$S10#"
    assert encode_arrival(40) == "$A40#"
    with pytest.raises(ValueError):
        encode_arrival(500)


def test_encode_cruise_commands():
    assert encode_cruise(75) == "$M75#" and encode_cruise(0) == "$M0#"
    assert encode_avoid_now() == "$N#"
    assert encode_wall(150) == "$V150#" and encode_report(100) == "$T100#"
    for bad in (lambda: encode_cruise(256), lambda: encode_wall(-1), lambda: encode_report(6000)):
        with pytest.raises(ValueError):
            bad()
