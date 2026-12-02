"""Preview the car's MJPEG feed with the mounted camera's orientation corrected."""

import argparse
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path

import cv2
import websocket

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from search_car.protocol import CONTROL_URL, STREAM_URL, encode_servo  # noqa: E402

WINDOW = "Car camera - Q / Esc to quit"
PERSON_WEIGHTS = Path(__file__).resolve().parents[1] / "models" / "yolo26n.pt"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-flip", action="store_true", help="Show the original camera feed.")
    parser.add_argument("--no-center", action="store_true", help="Keep the current pan angle.")
    parser.add_argument("--person", action="store_true", help="Show YOLO26n person detections.")
    parser.add_argument(
        "--record",
        action="store_true",
        help="Save the oriented camera frames before enhancement or detection.",
    )
    parser.add_argument(
        "--compare",
        action="store_true",
        help="Compare person detections on the same raw and enhanced frame.",
    )
    args = parser.parse_args()

    model = None
    enhancer = None
    if args.compare:
        from search_car.enhance import FrameEnhancer

        enhancer = FrameEnhancer()

    if args.person or args.compare:
        from ultralytics import YOLO

        if not PERSON_WEIGHTS.is_file():
            parser.error(f"缺少本地权重 {PERSON_WEIGHTS}")
        model = YOLO(PERSON_WEIGHTS)
        person_id = next(key for key, name in model.names.items() if name == "person")

    capture = cv2.VideoCapture(
        STREAM_URL,
        cv2.CAP_FFMPEG,
        [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 5000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 5000],
    )
    writer = None
    try:
        if not capture.isOpened():
            print("无法连接小车摄像头，请检查小车电源和 Wi-Fi 连接。", flush=True)
            return 1

        if not args.no_center:
            try:
                with closing(websocket.create_connection(CONTROL_URL, timeout=2)) as control:
                    control.send(encode_servo(90))
                print("已发送云台水平回中指令（90°），请对照车头确认朝向。", flush=True)
            except (OSError, websocket.WebSocketException) as exc:
                print(f"云台回中指令发送失败，继续显示视频：{exc}", flush=True)

        first_frame = True
        labels = ["Raw", "Enhanced"] if args.compare else ["Raw"]
        hits = dict.fromkeys(labels, 0)
        sample_frames = 0
        while True:
            ok, frame = capture.read()
            if not ok:
                print("读不到小车画面，视频流可能已中断。", flush=True)
                return 1

            frame_for_display = frame if args.no_flip else cv2.flip(frame, -1)
            if args.record:
                if writer is None:
                    folder = Path(__file__).resolve().parents[1] / "captures"
                    folder.mkdir(exist_ok=True)
                    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
                    path = folder / f"raw-{stamp}.avi"
                    height, width = frame.shape[:2]
                    # Fixed playback rate from the camera measurement in HARDWARE_PROTOCOL.md.
                    writer = cv2.VideoWriter(
                        str(path), cv2.VideoWriter_fourcc(*"FFV1"), 6.6, (width, height)
                    )
                    if not writer.isOpened():
                        raise RuntimeError(f"无法创建录像 {path}")
                    print(f"正在保存原片：{path}", flush=True)
                writer.write(frame_for_display)
            if model is not None:
                frames = [frame_for_display]
                if enhancer is not None:
                    frames.append(enhancer.apply(frame_for_display))
                results = model.predict(
                    frames, classes=[person_id], conf=0.25, imgsz=640, verbose=False
                )
                panels = []
                for label, result in zip(labels, results):
                    count = len(result.boxes)
                    hits[label] += int(count > 0)
                    panel = result.plot(line_width=1, font_size=9)
                    title = f"{label} | person: {count}" if args.compare else f"person: {count}"
                    cv2.putText(
                        panel,
                        title,
                        (6, 19),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.55,
                        (0, 255, 255),
                        1,
                        cv2.LINE_AA,
                    )
                    panels.append(panel)
                frame_for_display = cv2.hconcat(panels) if args.compare else panels[0]
                sample_frames += 1
                if sample_frames == 30:
                    summary = "，".join(f"{label} {hits[label]}/30" for label in labels)
                    print(f"最近 30 帧检出 person 的帧数：{summary}", flush=True)
                    sample_frames = 0
                    hits = dict.fromkeys(labels, 0)
            cv2.imshow(WINDOW, frame_for_display)
            key = cv2.waitKey(1) & 0xFF
            if first_frame:
                height, width = frame.shape[:2]
                orientation = "原始画面" if args.no_flip else "已校正上下和左右方向"
                print(f"已显示小车画面（{width}×{height}，{orientation}）。", flush=True)
                first_frame = False
            if key in (27, ord("q"), ord("Q")):
                return 0
            if cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                return 0
    except KeyboardInterrupt:
        return 0
    finally:
        if writer is not None:
            writer.release()
        capture.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    raise SystemExit(main())
