"""把小车录的视频自动标注成 YOLO 数据集（用预训练模型的某个 COCO 类当初始标签，再人工抽查）。

    # 有目标的视频（不同距离、角度、背景都录一些）
    ../.venv/bin/python tools/autolabel.py captures/recordings/rec_*.avi --name oolong  # bottle
    ../.venv/bin/python tools/autolabel.py captures/recordings/doll_*.avi --name doll --cls 0
    # 没有目标、但有其他瓶子/杂物的视频：当负样本（标签为空）
    ../.venv/bin/python tools/autolabel.py captures/recordings/neg_*.avi --name oolong --negative

输出 datasets/<name>/images|labels/{train,val}，按视频划分训练/验证（同一段视频不会两边都有），
并生成 datasets/<name>/review_<视频名>.jpg 方便人工检查标注框。漏标或框错的帧删掉即可。
"""

from __future__ import annotations

import argparse
import random
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]


def frames(path: Path, every: int):
    cap = cv2.VideoCapture(str(path))
    i = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        if i % every == 0:
            yield i, frame
        i += 1
    cap.release()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("videos", nargs="+", type=Path)
    ap.add_argument("--name", default="oolong")
    ap.add_argument("--every", type=int, default=3, help="每隔几帧取一帧（相邻帧几乎一样）")
    ap.add_argument("--conf", type=float, default=0.3)
    ap.add_argument(
        "--cls", type=int, default=39, help="用哪个 COCO 类做初始标签：39 bottle，0 person"
    )
    ap.add_argument("--negative", action="store_true", help="这些视频里没有目标：全部存成空标签")
    ap.add_argument("--val", type=float, default=0.2, help="验证集占视频数的比例")
    args = ap.parse_args()

    from ultralytics import YOLO

    model = YOLO(str(ROOT / "models" / "yolo26n.pt"))
    out = ROOT / "datasets" / args.name
    rng = random.Random(0)
    vids = sorted(args.videos)
    n_val = max(1, round(len(vids) * args.val)) if len(vids) > 1 else 0
    val_set = set(rng.sample(vids, n_val))
    for vid in vids:
        split = "val" if vid in val_set else "train"
        (out / "images" / split).mkdir(parents=True, exist_ok=True)
        (out / "labels" / split).mkdir(parents=True, exist_ok=True)
        thumbs, kept, empty = [], 0, 0
        for i, frame in frames(vid, args.every):
            h, w = frame.shape[:2]
            lines = []
            if not args.negative:
                r = model.predict(
                    frame, imgsz=640, conf=args.conf, classes=[args.cls], verbose=False
                )[0]
                boxes = r.boxes.xyxy.tolist()
                if not boxes:
                    empty += 1
                    continue  # 有目标的视频里没检出 → 不确定，跳过，别当负样本
                x0, y0, x1, y1 = max(boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
                cx, cy, bw, bh = (x0 + x1) / 2 / w, (y0 + y1) / 2 / h, (x1 - x0) / w, (y1 - y0) / h
                lines.append(f"0 {cx:.5f} {cy:.5f} {bw:.5f} {bh:.5f}")
                if len(thumbs) < 48:
                    t = frame.copy()
                    cv2.rectangle(t, (int(x0), int(y0)), (int(x1), int(y1)), (0, 255, 0), 2)
                    thumbs.append(cv2.resize(t, (160, 120)))
            stem = f"{vid.stem}_{i:05d}"
            cv2.imwrite(str(out / "images" / split / f"{stem}.jpg"), frame)
            (out / "labels" / split / f"{stem}.txt").write_text("\n".join(lines))
            kept += 1
        if thumbs:
            rows = [thumbs[k : k + 8] for k in range(0, len(thumbs), 8)]
            rows[-1] += [thumbs[0] * 0] * (8 - len(rows[-1]))
            cv2.imwrite(
                str(out / f"review_{vid.stem}.jpg"), cv2.vconcat([cv2.hconcat(r) for r in rows])
            )
        print(f"{vid.name}: {split}, kept {kept} frames, skipped {empty} without detection")
    print(f"dataset -> {out.relative_to(ROOT)}  (检查 review_*.jpg，删掉框错的帧)")


if __name__ == "__main__":
    main()
