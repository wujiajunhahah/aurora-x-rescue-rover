"""检测接口与检测线程（运动控制这一侧的接入点）。

视觉算法由视觉同学负责；这里只定义运动控制需要的最小接口：
给一帧 BGR 图像，返回若干 ``Detection``（归一化坐标）。替换检测器时只需实现 ``Detector``。
``YoloPersonDetector`` 只是让巡检能先跑起来的基线：原图直接跑预训练 YOLO26n 的 person 类，
没有增强、没有微调。
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from .camera import FrameHub
from .compass import ViewSig
from .patrol import Detection

ROOT = Path(__file__).resolve().parents[2]


class Detector(Protocol):
    name: str

    def detect(self, frame_bgr) -> list[Detection]: ...


# 目标：COCO 预训练类别，或自己训练的单类模型（models/<名字>.pt，tools/train_target.py 生成）
TARGETS = {
    "person": {"weights": "yolo26n.pt", "classes": [0], "label": "person"},
    "bottle": {"weights": "yolo26n.pt", "classes": [39], "label": "bottle"},
    "oolong": {"weights": "oolong.pt", "classes": None, "label": "oolong"},
}


class YoloDetector:
    """YOLO 检测器。imgsz=640 会把 320×240 的画面放大再推理，小目标（远处的瓶子）检出率明显更高。"""

    # conf 只是预筛：真正的门槛在巡检里（扫描 min_conf，锁定后 track_conf 更低）
    def __init__(self, target: str = "person", conf: float = 0.2, imgsz: int = 640):
        from ultralytics import YOLO

        spec = TARGETS[target]
        path = ROOT / "models" / spec["weights"]
        if not path.exists():
            raise FileNotFoundError(f"{path.name} 不存在：先用 tools/train_target.py 训练 {target}")
        self.model = YOLO(str(path))
        self.conf, self.imgsz, self.classes, self.label = (
            conf,
            imgsz,
            spec["classes"],
            spec["label"],
        )
        self.name = f"{path.stem} · {self.label} @ {imgsz}"
        try:
            import torch

            self.device = "mps" if torch.backends.mps.is_available() else "cpu"
        except ImportError:  # pragma: no cover
            self.device = "cpu"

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
        out = []
        for (x0, y0, x1, y1), c in zip(res.boxes.xyxy.tolist(), res.boxes.conf.tolist()):
            cx, cy, bw, bh = (x0 + x1) / 2 / w, (y0 + y1) / 2 / h, (x1 - x0) / w, (y1 - y0) / h
            out.append(Detection(cx, cy, bw, bh, c, self.label))
        return out


YoloPersonDetector = YoloDetector  # 兼容旧名字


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
