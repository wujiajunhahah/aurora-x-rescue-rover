"""摄像头视频：单一上游读取 + 多客户端分发，以及快照 / 录制。

ESP32 的 MJPEG 服务通常只支持一个客户端，所以只由服务端读一路，再分发给手机、电脑等所有查看者。
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

SOI, EOI = b"\xff\xd8", b"\xff\xd9"


class FrameHub:
    """保存最新一帧 JPEG，通知等待者，并估算帧率。"""

    def __init__(self):
        self._cond = threading.Condition()
        self.jpeg: bytes | None = None
        self.seq = 0
        self.fps = 0.0
        self._last_t = 0.0
        self.updated_at = 0.0
        self._listeners: list = []

    def put(self, jpeg: bytes) -> None:
        now = time.monotonic()
        if self._last_t:
            inst = 1 / max(now - self._last_t, 1e-3)
            self.fps = inst if not self.fps else 0.85 * self.fps + 0.15 * inst
        self._last_t = now
        with self._cond:
            self.jpeg, self.seq, self.updated_at = jpeg, self.seq + 1, now
            self._cond.notify_all()
        for fn in list(self._listeners):
            fn(jpeg)

    def wait_new(self, last_seq: int, timeout: float = 2.0) -> tuple[bytes | None, int]:
        with self._cond:
            if self.seq == last_seq:
                self._cond.wait(timeout)
            return self.jpeg, self.seq

    def age(self) -> float | None:
        return round(time.monotonic() - self.updated_at, 2) if self.updated_at else None

    def listen(self, fn) -> None:
        self._listeners.append(fn)

    def unlisten(self, fn) -> None:
        if fn in self._listeners:
            self._listeners.remove(fn)


FLIPS = ("none", "rot180", "vflip", "hflip")


def flip_jpeg(jpeg: bytes, flip: str) -> bytes:
    """摄像头装反时把画面转正：rot180 = 上下 + 左右，vflip 只上下，hflip 只左右。约 2 ms/帧。"""
    if flip == "none":
        return jpeg
    import cv2
    import numpy as np

    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return jpeg
    img = cv2.flip(img, {"rot180": -1, "vflip": 0, "hflip": 1}[flip])
    ok, out = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return out.tobytes() if ok else jpeg


class MjpegReader(threading.Thread):
    """读取摄像头的 MJPEG 流；断线自动重连。按 JPEG 起止标记切帧，不依赖 multipart 边界。"""

    def __init__(self, url: str, hub: FrameHub, flip: str = "none"):
        super().__init__(name="mjpeg-reader", daemon=True)
        self.url, self.hub, self.flip = url, hub, flip
        self.connected = False
        self.error = ""
        self._halt = threading.Event()

    def run(self) -> None:
        import requests

        session = requests.Session()
        session.trust_env = False  # 不走环境变量里的代理：摄像头在本地热点里
        while not self._halt.is_set():
            try:
                with session.get(self.url, stream=True, timeout=(3, 5)) as resp:
                    resp.raise_for_status()
                    self.connected, self.error = True, ""
                    buf = b""
                    for chunk in resp.iter_content(4096):
                        if self._halt.is_set():
                            return
                        buf += chunk
                        while True:
                            a = buf.find(SOI)
                            b = buf.find(EOI, a + 2) if a >= 0 else -1
                            if a < 0 or b < 0:
                                buf = buf[a:] if a >= 0 else buf[-1:]
                                break
                            self.hub.put(flip_jpeg(buf[a : b + 2], self.flip))
                            buf = buf[b + 2 :]
            except (OSError, requests.RequestException) as exc:
                self.error = f"{type(exc).__name__}: {exc}"[:160]
            self.connected = False
            self._halt.wait(1.5)

    def close(self) -> None:
        self._halt.set()


class Recorder:
    """把收到的帧写成 AVI（MJPG），用于采集装膜后的数据。"""

    def __init__(self, hub: FrameHub, out_dir: Path):
        self.hub, self.out_dir = hub, Path(out_dir)
        self.path: Path | None = None
        self.started_at = 0.0
        self.frames = 0
        self._writer = None
        self._times = None  # 同名 .times：每帧收到的时间
        self._lock = threading.Lock()

    @property
    def active(self) -> bool:
        return self._writer is not None

    def start(self) -> Path:
        import cv2

        with self._lock:
            if self._writer is not None:
                return self.path  # type: ignore[return-value]
            self.out_dir.mkdir(parents=True, exist_ok=True)
            self.path = self.out_dir / time.strftime("rec_%Y%m%d_%H%M%S.avi")
            self._writer = cv2.VideoWriter(
                str(self.path), cv2.VideoWriter_fourcc(*"MJPG"), 7.0, (320, 240)
            )
            # 每帧收到的时间（epoch 秒，一行一个）：AVI 只记名义 7 帧/秒，实际 5~8 帧/秒，
            # 复盘（replay.py）靠它把画面和运行记录精确对齐
            self._times = self.path.with_suffix(".times").open("w")
            self.started_at, self.frames = time.monotonic(), 0
        self.hub.listen(self._on_frame)
        return self.path

    def stop(self) -> Path | None:
        self.hub.unlisten(self._on_frame)
        with self._lock:
            if self._writer is None:
                return None
            self._writer.release()
            self._writer = None
            if self._times is not None:
                self._times.close()
                self._times = None
            return self.path

    def seconds(self) -> float:
        return round(time.monotonic() - self.started_at, 1) if self.active else 0.0

    def _on_frame(self, jpeg: bytes) -> None:
        import cv2
        import numpy as np

        frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            return
        frame = cv2.resize(frame, (320, 240)) if frame.shape[1] != 320 else frame
        with self._lock:
            if self._writer is not None:
                self._writer.write(frame)
                if self._times is not None:
                    self._times.write(f"{time.time():.3f}\n")
                self.frames += 1


def save_snapshot(jpeg: bytes, out_dir: Path) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / time.strftime("snap_%Y%m%d_%H%M%S.jpg")
    path.write_bytes(jpeg)
    return path
