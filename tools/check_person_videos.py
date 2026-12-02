"""Check YOLO26n person detections in local videos, with optional looping preview."""

import argparse
import csv
import math
import sys
from pathlib import Path
from tempfile import mkdtemp
from time import perf_counter

import cv2
from ultralytics import YOLO

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from search_car.enhance import mannequin_114_input  # noqa: E402


def detect_frame(model, person_id, frame, confidence, preset):
    options = {"imgsz": 640}
    if preset == "mannequin-114":
        frame = mannequin_114_input(frame)
        options = {"imgsz": 320, "device": "cpu"}
    return model.predict(frame, classes=[person_id], conf=confidence, verbose=False, **options)[0]


def comparison_frame(
    model, person_id, frame, confidence, frame_index, source_name, playback_label="Loop playback"
):
    """Show synchronized detector inputs with the fixed, verified 114 settings."""
    raw = model.predict(
        frame, classes=[person_id], conf=confidence, imgsz=640, device="cpu", verbose=False
    )[0]
    enhanced = detect_frame(model, person_id, frame, confidence, "mannequin-114")
    panels = []
    for result in (raw, enhanced):
        image = result.plot(line_width=1)
        height, width = image.shape[:2]
        scale = min(600 / width, 450 / height)
        image = cv2.resize(
            image, (round(width * scale), round(height * scale)), interpolation=cv2.INTER_LINEAR
        )
        height, width = image.shape[:2]
        panels.append(
            cv2.copyMakeBorder(
                image,
                0,
                450 - height,
                (600 - width) // 2,
                (601 - width) // 2,
                cv2.BORDER_CONSTANT,
                value=(32, 32, 32),
            )
        )
    display = cv2.copyMakeBorder(
        cv2.hconcat(panels), 202, 0, 0, 0, cv2.BORDER_CONSTANT, value=(32, 32, 32)
    )
    lines = [
        f"{source_name} | Frame {frame_index} | {playback_label} | Q / Esc: quit",
        "BGR -> GRAY float32 | Gaussian sigma=10 px | center=128 | gain=30 | offset=3",
        "Output = clip(128 + 30 * (gray - local_mean) / (local_std + 3), 0, 255)",
        "INTER_CUBIC scale=0.65 | padding L/R=60, T/B=35 px | BGR fill=(114,114,114)",
        f"YOLO26n | person=0 | conf={confidence:g} | CPU | imgsz Raw=640, Enhanced=320",
        "CLAHE=off | sharpening=off | Wiener=off | Gaussian border=REFLECT_101",
    ]
    for index, text in enumerate(lines):
        cv2.putText(
            display,
            text,
            (12, 24 + index * 27),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (235, 235, 235),
            1,
            cv2.LINE_AA,
        )
    for x, label, result in ((12, "Raw", raw), (612, "Enhanced", enhanced)):
        scores = ", ".join(f"{score:.3f}" for score in result.boxes.conf.cpu().tolist())
        caption = f"{label} | person: {len(result.boxes)}"
        if scores:
            caption += f" | confidence {scores}"
        cv2.putText(
            display,
            caption,
            (x, 193),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6,
            (100, 240, 150),
            1,
            cv2.LINE_AA,
        )
    return display


def preview_loop(model, person_id, source, confidence, preset=None, compare=False):
    window = "YOLO person - Q / Esc to quit"
    capture = cv2.VideoCapture(str(source))
    try:
        fps = capture.get(cv2.CAP_PROP_FPS)
        if not capture.isOpened() or not math.isfinite(fps) or fps <= 0:
            raise ValueError(f"无法读取视频或帧率：{source}")
        cv2.namedWindow(window, cv2.WINDOW_NORMAL)
        if compare:
            cv2.resizeWindow(window, 1200, 652)
        frame_index = 0
        while True:
            started = perf_counter()
            ok, frame = capture.read()
            if not ok:
                capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
                frame_index = 0
                ok, frame = capture.read()
                if not ok:
                    raise ValueError(f"无法回到视频开头：{source}")
            if compare:
                display = comparison_frame(
                    model, person_id, frame, confidence, frame_index, source.name
                )
            else:
                result = detect_frame(model, person_id, frame, confidence, preset)
                display = result.plot(line_width=1)
            cv2.imshow(window, display)
            frame_index += 1
            delay = max(1, round((1 / fps - (perf_counter() - started)) * 1000))
            key = cv2.waitKey(delay) & 0xFF
            if key in (27, ord("q"), ord("Q")):
                return
            if cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1:
                return
    except KeyboardInterrupt:
        return
    finally:
        capture.release()
        cv2.destroyAllWindows()


def check_clip(model, person_id, source, output, confidence=0.25, preset=None):
    capture = cv2.VideoCapture(str(source))
    writer = None
    frames = hits = streak = longest = 0
    try:
        fps = capture.get(cv2.CAP_PROP_FPS)
        if not capture.isOpened() or not math.isfinite(fps) or fps <= 0:
            raise ValueError(f"无法读取视频或帧率：{source}")
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            result = detect_frame(model, person_id, frame, confidence, preset)
            annotated = result.plot(line_width=1)
            if writer is None:
                height, width = annotated.shape[:2]
                writer = cv2.VideoWriter(
                    str(output), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height)
                )
                if not writer.isOpened():
                    raise OSError(f"无法写入：{output}")
            detected = len(result.boxes) > 0
            writer.write(annotated)
            frames += 1
            hits += int(detected)
            streak = streak + 1 if detected else 0
            longest = max(longest, streak)
        if frames == 0:
            raise ValueError(f"没有可解码的视频帧：{source}")
    finally:
        capture.release()
        if writer is not None:
            writer.release()
    return frames, hits, longest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("videos", type=Path, nargs="+")
    parser.add_argument("--loop", action="store_true", help="Loop one video in a preview window.")
    parser.add_argument(
        "--conf",
        type=float,
        default=0.25,
        help="Person detection confidence threshold (default: 0.25).",
    )
    parser.add_argument(
        "--preset",
        choices=["mannequin-114"],
        help="Apply the enhancement tested on clip 114 (CPU, imgsz=320).",
    )
    parser.add_argument(
        "--compare",
        action="store_true",
        help="Loop synchronized raw/enhanced panels with parameter captions.",
    )
    args = parser.parse_args()
    if args.loop and len(args.videos) != 1:
        parser.error("--loop 请只指定一个视频文件")
    if args.compare and (not args.loop or args.preset != "mannequin-114"):
        parser.error("--compare 需要同时指定 --loop --preset mannequin-114")
    if not math.isfinite(args.conf) or not 0 <= args.conf <= 1:
        parser.error("--conf 必须在 0 到 1 之间")
    weights = ROOT / "models/yolo26n.pt"
    if not weights.is_file():
        parser.error(f"缺少权重：{weights}")
    model = YOLO(weights)
    person_id = next(i for i, name in model.names.items() if name == "person")
    if args.loop:
        preview_loop(model, person_id, args.videos[0], args.conf, args.preset, args.compare)
        return
    runs = ROOT / "runs"
    runs.mkdir(exist_ok=True)
    folder = Path(mkdtemp(prefix=f"person-{args.preset or 'baseline'}-", dir=runs))
    print(f"结果目录：{folder}", flush=True)
    with (folder / "summary.csv").open("w", newline="", encoding="utf-8-sig") as file:
        table = csv.writer(file)
        table.writerow(["视频", "总帧数", "出现person框的帧数", "最长连续出框帧数"])
        for index, source in enumerate(args.videos, 1):
            output = folder / f"{index:02d}-{source.stem}.mp4"
            frames, hits, longest = check_clip(
                model, person_id, source, output, args.conf, args.preset
            )
            table.writerow([source.name, frames, hits, longest])
            print(f"{source.name}: {hits}/{frames} 帧出框，最长连续 {longest} 帧", flush=True)


if __name__ == "__main__":
    main()
