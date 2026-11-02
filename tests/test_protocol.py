import pytest

from search_car.protocol import Motion, encode_motion, encode_servo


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
