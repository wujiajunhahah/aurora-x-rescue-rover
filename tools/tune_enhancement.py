"""Manually tune enhancement and Gaussian Wiener deblurring with detection logs."""

import argparse
import csv
import hashlib
import json
import math
import sys
from datetime import datetime
from importlib.metadata import version
from pathlib import Path
from tempfile import mkdtemp
from time import perf_counter

import cv2
from ultralytics import YOLO

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from search_car.enhance import FrameEnhancer  # noqa: E402

WINDOW = "CV tuning - C/H: contrast/sharpen | D/N: deblur/K | S: save | Space | Q"

CONTROLS = {
    "c": ("CLAHE x10 (0=off)", 10, 0, 40),
    "h": ("Sharpen x100 (0=off)", 100, 0, 100),
    "d": ("Deblur sigma x10 (0=off)", 10, 0, 100),
    "n": ("Wiener K x10000", 10000, 100, 10000),
}


def ignore_change(value):
    pass


def enter_value(display, label, current, scale, minimum=0, maximum=2147483646):
    """Return a slider position, or None when editing is cancelled."""
    text = ""
    error = ""
    while True:
        panel = cv2.copyMakeBorder(display, 0, 70, 0, 0, cv2.BORDER_CONSTANT)
        y = display.shape[0] + 25
        prompt = f"{label} (current {current:g}): {text}_"
        cv2.putText(panel, prompt, (8, y), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 1)
        cv2.putText(
            panel,
            error or "Enter: apply | Esc: cancel | Backspace: delete",
            (8, y + 28),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (255, 255, 255),
            1,
        )
        cv2.imshow(WINDOW, panel)
        key = cv2.waitKey(30) & 0xFF
        if key == 27 or cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
            return None
        if key in (10, 13):
            try:
                value = float(text)
                if not math.isfinite(value) or not minimum / scale <= value <= maximum / scale:
                    raise ValueError
                return max(minimum, round(value * scale))
            except ValueError:
                error = f"Allowed: {minimum / scale:g} to {maximum / scale:g}"
        elif key in (8, 127):
            text = text[:-1]
            error = ""
        elif key in b"0123456789.":
            text += chr(key)
            error = ""


def tune(model, person_id, source, confidence):
    capture = cv2.VideoCapture(str(source))
    events = summary_file = None
    try:
        fps = capture.get(cv2.CAP_PROP_FPS)
        count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        if not capture.isOpened() or not math.isfinite(fps) or fps <= 0 or count < 1:
            raise ValueError(f"无法读取视频信息：{source}")
        cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL)
        cv2.resizeWindow(WINDOW, 1000, 700)
        cv2.createTrackbar("Frame (from 0)", WINDOW, 0, max(1, count - 1), ignore_change)
        for name, scale, initial, maximum in CONTROLS.values():
            cv2.createTrackbar(name, WINDOW, initial, maximum, ignore_change)
        cv2.setTrackbarMin("Wiener K x10000", WINDOW, 1)
        paused = True
        previous = None
        runs = ROOT / "runs"
        runs.mkdir(exist_ok=True)
        folder = Path(mkdtemp(prefix="manual-tuning-", dir=runs))
        events = (folder / "events.jsonl").open("w", encoding="utf-8")
        summary_file = (folder / "summary.csv").open("w", newline="", encoding="utf-8-sig")
        summary = csv.writer(summary_file)
        summary.writerow(
            [
                "type",
                "event",
                "frame",
                "video_time_s",
                "CLAHE",
                "sharpen",
                "deblur_sigma",
                "K",
                "threshold",
                "raw_count",
                "raw_max",
                "enhanced_count",
                "enhanced_max",
                "max_score_difference",
                "human_review",
            ]
        )
        metadata = {
            "source": str(source.resolve()),
            "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "weights": str(ROOT / "models/yolo26n.pt"),
            "weights_sha256": hashlib.sha256((ROOT / "models/yolo26n.pt").read_bytes()).hexdigest(),
            "fps": fps,
            "frame_count": count,
            "imgsz": 640,
            "confidence": confidence,
            "opencv_version": cv2.__version__,
            "ultralytics_version": version("ultralytics"),
            "torch_version": version("torch"),
            "model_type": type(model).__name__,
            "class_id": person_id,
            "class_name": "person",
            "deblur_model": "Gaussian PSF, DC-normalized Wiener, reflect padding",
            "enhancement_order": ["deblur", "CLAHE", "sharpen"],
            "tile_grid_size": [8, 8],
            "sharpen_sigma": 1.0,
            "review_keys": {"1": "correct_target", "2": "false_positive", "3": "missed_target"},
        }
        (folder / "session.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        maxima = {name: maximum for name, _, _, maximum in CONTROLS.values()}
        event_id = 0
        record = None
        print(f"自动记录目录：{folder}", flush=True)
        print(
            "C/H 输入对比度/锐化，D 输入模糊 sigma，N 输入 K。空格播放/暂停。"
            "1/2/3 标记增强侧正确/误检/漏检，S 保存当前图和数据，Q 退出。",
            flush=True,
        )
        while True:
            started = perf_counter()
            index = min(cv2.getTrackbarPos("Frame (from 0)", WINDOW), count - 1)
            values = [
                cv2.getTrackbarPos(name, WINDOW) / scale for name, scale, _, _ in CONTROLS.values()
            ]
            clip, gain, sigma, wiener_k = values
            state = (index, *values)
            if state != previous:
                if previous is None or index != previous[0]:
                    capture.set(cv2.CAP_PROP_POS_FRAMES, index)
                    ok, frame = capture.read()
                    if not ok:
                        raise ValueError(f"无法读取第 {index} 帧：{source}")
                process_started = perf_counter()
                enhanced = FrameEnhancer(clip, gain, sigma, wiener_k).apply(frame)
                enhance_ms = (perf_counter() - process_started) * 1000
                predict_started = perf_counter()
                results = model.predict(
                    [frame, enhanced],
                    classes=[person_id],
                    conf=confidence,
                    imgsz=640,
                    verbose=False,
                )
                predict_ms = (perf_counter() - predict_started) * 1000
                detections = [r.boxes.data.cpu().tolist() for r in results]
                scores = [[box[4] for box in boxes] for boxes in detections]
                maximum_scores = [max(side, default=None) for side in scores]
                difference = None
                if all(score is not None for score in maximum_scores):
                    difference = maximum_scores[1] - maximum_scores[0]
                event_id += 1
                prior_record = record
                record = {
                    **metadata,
                    "event_id": event_id,
                    "recorded_at": datetime.now().astimezone().isoformat(),
                    "frame_index_zero_based": index,
                    "video_time_s": index / fps,
                    "width": frame.shape[1],
                    "height": frame.shape[0],
                    "clip_limit": clip,
                    "sharpen_gain": gain,
                    "deblur_sigma": sigma,
                    "wiener_k": wiener_k,
                    "detections": detections,
                    "detection_columns": ["x1", "y1", "x2", "y2", "confidence", "class_id"],
                    "side_order": ["raw", "enhanced"],
                    "returned_confidences": scores,
                    "max_returned_confidences": maximum_scores,
                    "max_score_difference": difference,
                    "same_target_match": "unreviewed",
                    "enhance_ms": enhance_ms,
                    "batch_predict_ms": predict_ms,
                    "device": str(getattr(getattr(model, "predictor", None), "device", "unknown")),
                    "raw_luma_mean_std": cv2.meanStdDev(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)),
                    "human_review": "unreviewed",
                }
                parameter_names = ("clip_limit", "sharpen_gain", "deblur_sigma", "wiener_k")
                record["previous_event_id"] = (
                    prior_record["event_id"] if prior_record is not None else None
                )
                record["parameter_changes"] = {
                    name: {"before": prior_record[name], "after": record[name]}
                    for name in parameter_names
                    if prior_record is not None and prior_record[name] != record[name]
                }
                record["enhanced_max_change_from_previous_same_frame"] = None
                if (
                    prior_record is not None
                    and prior_record["frame_index_zero_based"] == index
                    and maximum_scores[1] is not None
                    and prior_record["max_returned_confidences"][1] is not None
                ):
                    record["enhanced_max_change_from_previous_same_frame"] = (
                        maximum_scores[1] - prior_record["max_returned_confidences"][1]
                    )
                record["raw_luma_mean_std"] = [float(v.item()) for v in record["raw_luma_mean_std"]]
                record["enhanced_luma_mean_std"] = [
                    float(v.item())
                    for v in cv2.meanStdDev(cv2.cvtColor(enhanced, cv2.COLOR_BGR2GRAY))
                ]
                events.write(json.dumps({"type": "frame", **record}, ensure_ascii=False) + "\n")
                events.flush()
                summary.writerow(
                    [
                        "frame",
                        event_id,
                        index,
                        index / fps,
                        *values,
                        confidence,
                        len(scores[0]),
                        maximum_scores[0],
                        len(scores[1]),
                        maximum_scores[1],
                        difference,
                        "unreviewed",
                    ]
                )
                summary_file.flush()
                panels = []
                for label, result in zip(("Raw", "Enhanced"), results):
                    panel = result.plot(line_width=1)
                    maximum = max(
                        (box[4] for box in result.boxes.data.cpu().tolist()), default=None
                    )
                    maximum_text = f"{maximum:.3f}" if maximum is not None else "N/A"
                    title = f"{label} | n={len(result.boxes)} max={maximum_text}"
                    cv2.putText(
                        panel, title, (5, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1
                    )
                    panels.append(panel)
                display = cv2.hconcat(panels)
                image_height = display.shape[0]
                display = cv2.copyMakeBorder(display, 0, 50, 0, 0, cv2.BORDER_CONSTANT)
                cv2.putText(
                    display,
                    f"Frame {index} | CLAHE {clip:.1f} | Sharpen {gain:.2f}",
                    (5, image_height + 18),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.45,
                    (0, 255, 255),
                    1,
                )
                cv2.putText(
                    display,
                    f"Deblur sigma {sigma:.1f} | K {wiener_k:.4f} | YOLO conf {confidence:.2f}",
                    (5, image_height + 40),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.45,
                    (0, 255, 255),
                    1,
                )
                previous = state
            cv2.imshow(WINDOW, display)
            delay = 30 if paused else max(1, round((1 / fps - (perf_counter() - started)) * 1000))
            key = cv2.waitKey(delay) & 0xFF
            if key in (27, ord("q"), ord("Q")):
                return
            if cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                return
            if key == ord(" "):
                paused = not paused
            letter = chr(key).lower()
            if letter in CONTROLS:
                paused = True
                name, scale, _, _ = CONTROLS[letter]
                current = cv2.getTrackbarPos(name, WINDOW) / scale
                minimum = 1 if letter == "n" else 0
                limit = CONTROLS[letter][3] if letter in ("d", "n") else 2147483646
                position = enter_value(display, name.split()[0], current, scale, minimum, limit)
                if cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                    return
                if position is not None:
                    maxima[name] = max(maxima[name], position)
                    cv2.setTrackbarMax(name, WINDOW, maxima[name])
                    cv2.setTrackbarPos(name, WINDOW, position)
                continue
            if key in (ord("1"), ord("2"), ord("3")):
                paused = True
                record["human_review"] = metadata["review_keys"][chr(key)]
                events.write(
                    json.dumps(
                        {
                            "type": "review",
                            "event_id": event_id,
                            "human_review": record["human_review"],
                        }
                    )
                    + "\n"
                )
                events.flush()
                summary.writerow(
                    [
                        "review",
                        event_id,
                        index,
                        index / fps,
                        *values,
                        confidence,
                        len(scores[0]),
                        maximum_scores[0],
                        len(scores[1]),
                        maximum_scores[1],
                        difference,
                        record["human_review"],
                    ]
                )
                summary_file.flush()
                print(f"事件 {event_id} 人工判定：{record['human_review']}", flush=True)
            if key in (ord("s"), ord("S")):
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
                shot = folder / stamp
                if not cv2.imwrite(str(shot.with_suffix(".png")), display):
                    raise OSError("对照图保存失败")
                shot.with_suffix(".json").write_text(
                    json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                print(f"已保存对照图和参数：{shot}", flush=True)
            if not paused:
                cv2.setTrackbarPos("Frame (from 0)", WINDOW, (index + 1) % count)
    except KeyboardInterrupt:
        return
    finally:
        if events is not None:
            events.close()
        if summary_file is not None:
            summary_file.close()
        capture.release()
        cv2.destroyAllWindows()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("--conf", type=float, default=0.25)
    args = parser.parse_args()
    if not args.video.is_file():
        parser.error(f"视频不存在：{args.video}")
    if not math.isfinite(args.conf) or not 0 <= args.conf <= 1:
        parser.error("--conf 必须在 0 到 1 之间")
    weights = ROOT / "models/yolo26n.pt"
    if not weights.is_file():
        parser.error(f"缺少本地权重：{weights}")
    model = YOLO(weights)
    person_id = next(i for i, name in model.names.items() if name == "person")
    tune(model, person_id, args.video, args.conf)


if __name__ == "__main__":
    main()
