"""Compare raw and mannequin-114 YOLO inputs from the live car camera."""

import argparse
import sys
from pathlib import Path
from threading import Condition, Event, Thread
from time import monotonic

import cv2
from check_person_videos import comparison_frame
from ultralytics import YOLO

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from search_car.protocol import STREAM_URL  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
WINDOW = "LIVE - Raw YOLO | CV + YOLO - Q / Esc to quit"


class LatestFrame:
    """Continuously drain the stream while inference consumes the latest frame."""

    def __init__(self, capture):
        self.capture = capture
        self.condition = Condition()
        self.stop = Event()
        self.sequence = 0
        self.sample = None
        self.failed = False
        self.thread = Thread(target=self.read, daemon=True)

    def read(self):
        try:
            while not self.stop.is_set():
                ok, frame = self.capture.read()
                if not ok:
                    break
                with self.condition:
                    self.sequence += 1
                    self.sample = (self.sequence, monotonic(), frame)
                    self.condition.notify_all()
        finally:
            self.capture.release()
            with self.condition:
                self.failed = True
                self.condition.notify_all()

    def next(self, previous):
        with self.condition:
            ready = self.condition.wait_for(
                lambda: self.sequence > previous or self.failed, timeout=5.5
            )
            if not ready or self.failed:
                raise RuntimeError("摄像头视频中断或超过 5 秒未收到新帧。")
            return self.sample

    def close(self):
        self.stop.set()
        self.thread.join(timeout=6)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-flip", action="store_true", help="Keep original orientation.")
    args = parser.parse_args()
    weights = ROOT / "models/yolo26n.pt"
    if not weights.is_file():
        parser.error(f"缺少本地权重 {weights}")
    model = YOLO(weights)
    person_id = next(key for key, name in model.names.items() if name == "person")
    capture = cv2.VideoCapture(
        STREAM_URL,
        cv2.CAP_FFMPEG,
        [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 5000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 5000],
    )
    if not capture.isOpened():
        capture.release()
        print("无法连接摄像头。请连接 Yahboom_ESP32_WIFI，关闭代理 TUN 后重试。", flush=True)
        return 1
    reader = LatestFrame(capture)
    reader.thread.start()
    sequence = 0
    print("实时双画面：左侧原画 + YOLO，右侧固定增强 + YOLO。Q / Esc 退出。", flush=True)
    print("sigma=10, gain=30, center=128, offset=3, scale=0.65, pad=60/35, conf=0.25", flush=True)
    try:
        cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL)
        cv2.resizeWindow(WINDOW, 1200, 652)
        while True:
            sequence, received, frame = reader.next(sequence)
            frame = frame if args.no_flip else cv2.flip(frame, -1)
            started = monotonic()
            shown = comparison_frame(model, person_id, frame, 0.25, sequence, "Car camera", "LIVE")
            cv2.putText(
                shown,
                f"Pair processing: {(monotonic() - started) * 1000:.0f} ms"
                f" | received frame age: {(monotonic() - received) * 1000:.0f} ms",
                (12, 648),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.42,
                (235, 235, 235),
                1,
                cv2.LINE_AA,
            )
            cv2.imshow(WINDOW, shown)
            if cv2.waitKey(1) & 0xFF in (27, ord("q"), ord("Q")):
                return 0
            if cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                return 0
    except KeyboardInterrupt:
        return 0
    except RuntimeError as exc:
        print(str(exc), flush=True)
        return 1
    finally:
        reader.close()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    raise SystemExit(main())
