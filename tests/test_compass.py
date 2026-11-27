"""视觉罗盘与覆盖图（纯 Python，用合成的 360° 全景纹理验证）。"""

import math
import random

import pytest

from search_car.compass import Panorama, Strip
from search_car.coverage import CoverageMap

HFOV, COLS = 62.0, 64
SERVO_PANS = (-54, -27, 0, 27, 54)  # 一个扇区 5 个舵机视点相对车头的方位


def panorama(seed=0, n=720):
    """一圈 360° 的平滑随机纹理（每 0.5° 一个样本），像房间四周的家具、门框。"""
    rng = random.Random(seed)
    raw = [rng.random() for _ in range(n)]
    return [sum(raw[(i + k) % n] for k in range(-3, 4)) / 7 for i in range(n)]


def view(pano, center, noise=0.01, rng=None):
    rng = rng or random.Random(1)
    n, dpc, out = len(pano), HFOV / COLS, []
    for c in range(COLS):
        x = ((center - HFOV / 2 + (c + 0.5) * dpc) % 360) / 360 * n
        i, f = int(x), x - int(x)
        out.append(pano[i % n] * (1 - f) + pano[(i + 1) % n] * f + rng.gauss(0, noise))
    return tuple(out)


def sector(pano, heading, seed=0):
    """车头朝 heading 时扫一个扇区，拼成扇区全景（方位相对车头）。"""
    s = Strip(HFOV)
    for k, pan in enumerate(SERVO_PANS):
        s.add_view(pan, view(pano, heading + pan, rng=random.Random(seed * 10 + k)))
    return s


@pytest.mark.parametrize("model_error", [-40, -20, 0, 15, 35])
def test_compass_measures_turn_error(model_error):
    """车实际转了 120°，转动模型估计转了 120+误差：罗盘要测出误差（校正量 = -误差）。"""
    tex = panorama(3)
    pano = Panorama()
    pano.add(sector(tex, 0.0), 0.0)
    fix = pano.register(sector(tex, 120.0, seed=1), 120.0 + model_error, window=60)
    assert fix is not None, model_error
    assert abs(fix.correction + model_error) <= 2, fix
    assert fix.overlap >= 40  # 120° 转身后扇区全景与世界全景重叠约 50°


def test_compass_detects_car_that_did_not_turn():
    """车没转：扇区全景和上一扇区完全一样，全圈搜索应测出「实际转角 ≈ 0」。"""
    tex = panorama(5)
    pano = Panorama()
    pano.add(sector(tex, 30.0), 30.0)
    fix = pano.register(sector(tex, 30.0, seed=2), 30.0 + 120, 180, min_overlap=45, min_score=0.95)
    assert fix is not None and abs(fix.correction + 120) <= 2


def test_compass_refuses_featureless_walls():
    """白墙：连噪声都一样也不能给出结果。"""
    flat = [0.5] * 720
    pano = Panorama()
    pano.add(sector(flat, 0.0), 0.0)
    assert pano.register(sector(flat, 120.0), 110.0, window=60) is None


def test_compass_refuses_when_there_is_no_real_overlap():
    """转了 200°：新扇区和已知全景几乎不重叠。宁可测不出，也不能拿偶然的相似当结果。"""
    tex = panorama(9)
    pano = Panorama()
    pano.add(sector(tex, 0.0), 0.0)
    fix = pano.register(sector(tex, 200.0, seed=3), 200.0, window=60)
    assert fix is None or abs(fix.correction) <= 2


def test_strip_merges_overlapping_views():
    s = Strip(HFOV)
    s.add_view(0, tuple([0.2] * COLS))
    s.add_view(27, tuple([0.6] * COLS))
    xs = [x for x, _ in s.samples()]
    assert len(s.samples()) == 2 * COLS  # 每列按真实方位保存，不合并、不取整
    assert 88 <= len(s) <= 90  # 两个视点合起来覆盖约 27 + 62 度
    assert math.isclose(min(xs), -HFOV / 2 + HFOV / COLS / 2)


def test_coverage_marks_and_reports_unseen():
    cov = CoverageMap(24)
    cov.mark(0.0, 25.0, 0.1)
    assert cov.at(5.0) < 0.2 and cov.at(180.0) == 1.0
    assert 30 <= cov.seen_deg() <= 60 and math.isclose(cov.residual(), 1.0)
