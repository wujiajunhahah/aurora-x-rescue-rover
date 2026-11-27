"""在自己的数据上微调 YOLO26n，得到单类目标模型 models/<name>.pt（控制台用 --target <name>）。

    .venv/bin/python tools/train_target.py --name oolong --epochs 40

数据来自 tools/autolabel.py。Mac 上用 MPS，几百张图大约十几分钟。
训练完会打印验证集的 mAP；拿它和预训练 bottle 类在同一批验证图上的结果对比，确实更好才换用。
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="oolong")
    ap.add_argument("--epochs", type=int, default=40)
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--batch", type=int, default=16)
    args = ap.parse_args()

    data_dir = ROOT / "datasets" / args.name
    if not (data_dir / "images" / "train").exists():
        raise SystemExit(f"{data_dir} 没有数据：先运行 tools/autolabel.py")
    yaml = data_dir / "data.yaml"
    yaml.write_text(
        f"path: {data_dir}\ntrain: images/train\nval: images/val\nnames:\n  0: {args.name}\n"
    )

    import torch
    from ultralytics import YOLO

    device = "mps" if torch.backends.mps.is_available() else "cpu"
    model = YOLO(str(ROOT / "models" / "yolo26n.pt"))
    res = model.train(
        data=str(yaml),
        epochs=args.epochs,
        imgsz=args.imgsz,
        batch=args.batch,
        device=device,
        project=str(ROOT / "runs"),
        name=args.name,
        exist_ok=True,
        patience=10,  # 验证集不再变好就提前停
        # 增强贴近小车摄像头：亮度、轻度模糊、缩放
        hsv_v=0.4,
        scale=0.6,
        fliplr=0.5,
        mosaic=1.0,
    )
    best = Path(res.save_dir) / "weights" / "best.pt"
    dst = ROOT / "models" / f"{args.name}.pt"
    shutil.copy(best, dst)
    print(
        f"saved {dst.relative_to(ROOT)}；控制台启动：./scripts/run_console.sh --target {args.name}"
    )


if __name__ == "__main__":
    main()
