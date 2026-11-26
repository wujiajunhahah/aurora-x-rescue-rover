"""目标注册表与检测器组装：换目标、换模型、加增强都只改配置。"""

import sys
import types
from dataclasses import fields

import pytest

from search_car.detection import Detection
from search_car.patrol import PatrolConfig
from search_car.targets import get_target, load_targets
from search_car.vision import EnhancedDetector, build_detector

np = pytest.importorskip("numpy")


def test_every_target_is_valid():
    """targets.json 里每个目标的靠近参数都是 PatrolConfig 的字段；oolong 沿用 bottle。"""
    names = {f.name for f in fields(PatrolConfig)}
    targets = load_targets()
    assert {"person", "bottle", "oolong", "mannequin"} <= set(targets)
    for t in targets.values():
        assert set(t.patrol) <= names, (t.name, set(t.patrol) - names)
        assert "weights" in t.detector or ":" in t.detector.get("kind", "yolo")
        PatrolConfig(**t.patrol)
    assert targets["oolong"].patrol == targets["bottle"].patrol
    assert targets["bottle"].patrol["approach_ms"] == (600, 400, 250)


def test_unknown_target_lists_choices():
    with pytest.raises(KeyError, match="bottle"):
        get_target("unicorn")


class FakeDetector:
    """视觉同学自己的检测器：只要有 name 和 detect()。"""

    def __init__(self, box=(0.5, 0.5, 0.2, 0.4)):
        self.box, self.name, self.seen = box, "fake", None

    def detect(self, frame_bgr):
        self.seen = frame_bgr.shape
        return [Detection(*self.box, 0.9, "x")]


def shrink_and_pad(frame):
    """模仿 cv 分支的 mannequin_114_input：缩放 0.5、左右各补 10、上下各补 5。"""
    small = frame[::2, ::2]
    return np.pad(small, ((5, 5), (10, 10), (0, 0)))


@pytest.fixture
def plugin_module():
    mod = types.ModuleType("vision_plugin_for_test")
    mod.FakeDetector, mod.shrink_and_pad = FakeDetector, shrink_and_pad
    sys.modules[mod.__name__] = mod
    yield mod.__name__
    del sys.modules[mod.__name__]


def test_custom_detector_class_by_import_path(plugin_module):
    det = build_detector({"kind": f"{plugin_module}:FakeDetector", "box": (0.25, 0.5, 0.1, 0.1)})
    assert isinstance(det, FakeDetector) and det.box[0] == 0.25


def test_enhancer_with_letterbox_maps_boxes_back(plugin_module):
    """增强把 40×20 的图缩成 20×10 再补边成 40×20：增强图里的框要换回原图坐标。"""
    # 原图里目标中心在 (30, 8) 像素 → 增强图里在 (10 + 15, 5 + 4) = (25, 9)
    inner = FakeDetector(box=(25 / 40, 9 / 20, 4 / 40, 2 / 20))
    det = EnhancedDetector(inner, shrink_and_pad, {"scale": 0.5, "pad_x": 10, "pad_y": 5})
    (d,) = det.detect(np.zeros((20, 40, 3), np.uint8))
    assert inner.seen == (20, 40, 3)
    assert d.cx == pytest.approx(30 / 40) and d.cy == pytest.approx(8 / 20)
    assert d.w == pytest.approx(8 / 40) and d.h == pytest.approx(4 / 20)
    assert "shrink_and_pad" in det.name


def test_boxes_in_the_padding_are_dropped(plugin_module):
    inner = FakeDetector(box=(2 / 40, 0.5, 0.05, 0.1))  # 落在左边补边里
    det = EnhancedDetector(inner, shrink_and_pad, {"scale": 0.5, "pad_x": 10, "pad_y": 5})
    assert det.detect(np.zeros((20, 40, 3), np.uint8)) == []


def test_build_detector_wraps_enhancer_from_config(plugin_module):
    det = build_detector(
        {
            "kind": f"{plugin_module}:FakeDetector",
            "enhance": f"{plugin_module}:shrink_and_pad",
            "letterbox": {"scale": 0.5, "pad_x": 10, "pad_y": 5},
        }
    )
    assert isinstance(det, EnhancedDetector) and det.scale == 0.5
