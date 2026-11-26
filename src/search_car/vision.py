"""检测器的构建与检测线程（巡检这一侧的接入点）。

接口在 ``detection.py``；目标、模型、增强都在 ``config/targets.json`` 里配，
``build_detector`` 按配置组装。
视觉同学换模型或加增强，只需要在配置里写 ``"包.模块:类名/函数名"``，不用改这里和巡检。
"""

from __future__ import annotations

import importlib
import threading
import time
from collections.abc import Callable
from pathlib import Path

from .camera import FrameHub
from .compass import ViewSig
from .detection import Detection, Detector, Enhancer

ROOT = Path(__file__).resolve().parents[2]


def _device() -> str:
    try:
        import torch

        return "mps" if torch.backends.mps.is_available() else "cpu"
    except ImportError:  # pragma: no cover
        return "cpu"


class YoloDetector:
    """Ultralytics YOLO。imgsz=640 会把 320×240 放大再推理，远处小目标检出率明显更高。

    conf 只是预筛：真正的门槛在巡检里（扫描 min_conf，锁定后 track_conf 更低）。
    """

    def __init__(
        self,
        weights: str = "yolo26n.pt",
        classes: list[int] | None = None,
        label: str = "target",
        conf: float = 0.2,
        imgsz: int = 640,
        device: str | None = None,
    ):
        from ultralytics import YOLO

        path = ROOT / "models" / weights
        if not path.exists():
            raise FileNotFoundError(f"{path.name} 不存在：先用 tools/train_target.py 训练")
        self.model = YOLO(str(path))
        self.classes, self.label, self.conf, self.imgsz = classes, label, conf, imgsz
        self.device = device or _device()
        self.name = f"{path.stem} · {label} @ {imgsz}"

    def detect(self, frame_bgr) -> list[Detection]:
        h, w = frame_bgr.shape[:2]
        res = self.model.predict(
            frame_bgr,
            imgsz=self.imgsz,
            conf=self.conf,
            classes=self.classes,
            device=self.device,
            verbose=False,
        )[0]
        return [
            Detection(
                (x0 + x1) / 2 / w, (y0 + y1) / 2 / h, (x1 - x0) / w, (y1 - y0) / h, c, self.label
            )
            for (x0, y0, x1, y1), c in zip(res.boxes.xyxy.tolist(), res.boxes.conf.tolist())
        ]


class EnhancedDetector:
    """先增强再检测，框坐标换回原图。

    增强可以改变画面大小（例如缩放 + 补边）：letterbox = {scale, pad_x, pad_y} 表示
    「增强图 = 原图缩放 scale 倍、左边补 pad_x、上边补 pad_y 像素」，据此把框映射回原图。
    """

    def __init__(self, inner: Detector, enhance: Enhancer, letterbox: dict | None = None):
        self.inner, self.enhance = inner, enhance
        lb = letterbox or {}
        self.scale, self.pad_x, self.pad_y = (
            lb.get("scale", 1.0),
            lb.get("pad_x", 0.0),
            lb.get("pad_y", 0.0),
        )
        self.name = f"{inner.name} + {getattr(enhance, '__name__', 'enhance')}"

    def detect(self, frame_bgr) -> list[Detection]:
        h0, w0 = frame_bgr.shape[:2]
        img = self.enhance(frame_bgr)
        h1, w1 = img.shape[:2]
        s, px, py = self.scale, self.pad_x, self.pad_y
        out = []
        for d in self.inner.detect(img):
            cx = (d.cx * w1 - px) / s / w0
            cy = (d.cy * h1 - py) / s / h0
            if 0.0 <= cx <= 1.0 and 0.0 <= cy <= 1.0:  # 落在补边里的框不是原图里的东西
                out.append(Detection(cx, cy, d.w * w1 / s / w0, d.h * h1 / s / h0, d.conf, d.label))
        return out


def _load(ref: str):
    """ "包.模块:名字" → 对象。"""
    module, _, attr = ref.partition(":")
    if not attr:
        raise ValueError(f"{ref!r} 应写成 '包.模块:名字'")
    return getattr(importlib.import_module(module), attr)


DETECTOR_KINDS: dict[str, Callable[..., Detector]] = {"yolo": YoloDetector}


def build_detector(spec: dict) -> Detector:
    """按 targets.json 里的 detector 配置组装检测器。

    kind：内置名字（yolo）或 "包.模块:类名"；enhance：可选 "包.模块:函数"（BGR → BGR）；
    letterbox：增强改变了画面大小时的映射参数；其余字段作为检测器构造参数。
    """
    spec = dict(spec)
    kind = spec.pop("kind", "yolo")
    enhance, letterbox = spec.pop("enhance", None), spec.pop("letterbox", None)
    factory = DETECTOR_KINDS.get(kind) or _load(kind)
    det = factory(**spec)
    return EnhancedDetector(det, _load(enhance), letterbox) if enhance else det


class MockDetector:
    """模拟器用：直接从模拟世界读出「人」的位置（不看画面）。"""

    name = "simulated detector"

    def __init__(self, world):
        self.world = world

    def detect(self, frame_bgr) -> list[Detection]:
        return self.world.detect()


def view_signature(frame_bgr, cols: int = 64) -> ViewSig:
    """一帧的签名：16×12 灰度缩略图（判断车有没有动）+ 亮度剖面（视觉罗盘用）。

    剖面只取画面 30%~60% 高度这一带（地平线附近的墙面、家具）：
    天花板常常一片白，近处地面在车转动时视差大，都不适合比对朝向。
    """
    import cv2

    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    h = gray.shape[0]
    small = cv2.resize(gray, (16, 12), interpolation=cv2.INTER_AREA) / 255.0
    band = gray[int(0.3 * h) : int(0.6 * h)]
    profile = cv2.resize(band, (cols, 1), interpolation=cv2.INTER_AREA).ravel() / 255.0
    return ViewSig(tuple(float(x) for x in small.ravel()), tuple(float(x) for x in profile))


class DetectionWorker(threading.Thread):
    """只处理最新一帧：检测慢于出帧时自动丢帧，不积压。结果带上该帧到达电脑的时间。"""

    def __init__(self, hub: FrameHub, make_detector: Callable[[], Detector], on_result):
        super().__init__(name="detection-worker", daemon=True)
        self.hub, self.make_detector, self.on_result = hub, make_detector, on_result
        self.detector: Detector | None = None
        self.state = "loading"
        self.error = ""
        self.ms = 0.0
        self.processed = 0
        self.last: list[Detection] = []
        self._halt = threading.Event()

    def run(self) -> None:
        import cv2
        import numpy as np

        try:
            self.detector = self.make_detector()
            self.state = "ready"
        except Exception as exc:  # noqa: BLE001  检测器加载失败不能拖垮遥控
            self.state, self.error = "failed", f"{type(exc).__name__}: {exc}"[:200]
            return
        seq = 0
        while not self._halt.is_set():
            jpeg, seq2 = self.hub.wait_new(seq, timeout=1.0)
            if jpeg is None or seq2 == seq:
                continue
            seq, t_frame = seq2, self.hub.updated_at
            frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
            if frame is None:
                continue
            t0 = time.monotonic()
            try:
                dets = self.detector.detect(frame)
            except Exception as exc:  # noqa: BLE001
                self.error = f"{type(exc).__name__}: {exc}"[:200]
                continue
            self.ms = (
                0.8 * self.ms + 0.2 * (time.monotonic() - t0) * 1000
                if self.ms
                else (time.monotonic() - t0) * 1000
            )
            self.last, self.processed = dets, self.processed + 1
            self.on_result(t_frame, dets, view_signature(frame))

    def close(self) -> None:
        self._halt.set()

    def snapshot(self) -> dict:
        return {
            "name": getattr(self.detector, "name", None),
            "state": self.state,
            "error": self.error,
            "ms": round(self.ms, 1),
            "processed": self.processed,
            "detections": [
                {"cx": d.cx, "cy": d.cy, "w": d.w, "h": d.h, "conf": round(d.conf, 2)}
                for d in self.last
            ],
        }
