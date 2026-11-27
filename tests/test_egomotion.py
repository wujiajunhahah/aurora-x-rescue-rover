"""从画面估计车自身运动：用合成图像验证（已知答案）。"""

import pytest

np = pytest.importorskip("numpy")  # CI 不装 numpy / OpenCV
cv2 = pytest.importorskip("cv2")

from search_car.egomotion import focus_of_expansion, image_change, image_shift  # noqa: E402


def _scene(seed=0, w=320, h=240):
    rng = np.random.default_rng(seed)
    img = cv2.GaussianBlur(rng.uniform(0, 255, (h, w)).astype(np.float32), (0, 0), 2.0)
    for _ in range(60):  # 加些有棱角的块，像真实场景里的家具、门框
        x, y = rng.integers(0, w - 20), rng.integers(0, h - 20)
        cv2.rectangle(
            img,
            (int(x), int(y)),
            (int(x + rng.integers(6, 30)), int(y + rng.integers(6, 30))),
            float(rng.uniform(0, 255)),
            -1,
        )
    return img


def _zoom(img, cx, cy, s):
    m = np.float32([[s, 0, (1 - s) * cx], [0, s, (1 - s) * cy]])
    return cv2.warpAffine(
        img, m, img.shape[::-1], flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT
    )


@pytest.mark.parametrize("fx", [70, 120, 160, 210, 250])
def test_focus_of_expansion_finds_the_heading(fx):
    """前进 = 以前进方向为中心放大：估计出的焦点横坐标误差 < 8 px（视场角 64° 时约 1.6°）。"""
    a = _scene(fx)
    b = _zoom(a, fx, 125, 1.03)
    e = focus_of_expansion(a, b)
    assert e is not None and e.expanding
    assert abs(e.x - fx) < 8, e


def test_backward_motion_is_contraction():
    a = _scene(3)
    e = focus_of_expansion(a, _zoom(a, 160, 120, 0.97))
    assert e is not None and not e.expanding


def test_no_motion_gives_no_estimate():
    a = _scene(4)
    assert focus_of_expansion(a, a.copy()) is None


def test_shift_and_change():
    a = _scene(5)
    b = np.roll(a, -12, axis=1)
    dx, resp = image_shift(a, b)
    assert abs(dx + 12) < 1 and resp > 0.3
    assert image_change(a, a) < 1e-6 < image_change(a, b)
    image_shift(a, b)
    assert np.array_equal(b, np.roll(a, -12, axis=1)), "输入图像不能被改写"
