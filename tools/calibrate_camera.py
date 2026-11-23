"""巡检参数标定：用摄像头自己测视场角、舵机方向、原地转速，以及检测器的单帧检测率。

先启动控制台服务（真机或 --mock），再运行：
    .venv/bin/python tools/calibrate_camera.py servo    # 视场角 + 舵机方向（小车不动）
    .venv/bin/python tools/calibrate_camera.py rotate   # 原地转速（小车会原地转几下，先确认安全）
    .venv/bin/python tools/calibrate_camera.py detect   # 单帧检测率（人站在 1~3 m 处，持续 20 s）
结果写入 config/patrol.json，服务重启后生效。

原理：相邻两张画面的整体平移用相位相关（cv2.phaseCorrelate）求出。
舵机转 Δ 度、画面平移 dx 像素，则 每像素角度 = Δ/dx，视场角 = 画面宽度 × 每像素角度。
标定时建议**取下模糊膜**，对着有纹理且 2 m 以外的场景。
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "patrol.json"


def api(base: str, path: str, body: dict | None = None):
    req = urllib.request.Request(base + path, method="POST" if body is not None else "GET")
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        req.add_header("Content-Type", "application/json")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 不走代理
    with opener.open(req, data=data, timeout=5) as r:
        raw = r.read()
    return raw if path.endswith(".jpg") else json.loads(raw)


def grab(base: str):
    import cv2
    import numpy as np

    raw = api(base, "/api/frame.jpg")
    img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_GRAYSCALE)
    return img.astype("float32")


def shift(a, b) -> tuple[float, float]:
    import cv2

    win = cv2.createHanningWindow(a.shape[::-1], cv2.CV_32F)
    (dx, _), resp = cv2.phaseCorrelate(a, b, win)
    return dx, resp


def wait_fresh(base: str, settle: float) -> None:
    time.sleep(settle)
    seq = api(base, "/api/status")["detector"].get("processed", 0)
    t0 = time.time()
    while time.time() - t0 < 2:  # 再等至少一帧新画面
        time.sleep(0.05)
        if api(base, "/api/status")["detector"].get("processed", 0) != seq:
            return


def calib_servo(base: str, a: int = 84, b: int = 96) -> dict:
    shifts = []
    for _ in range(3):
        api(base, "/api/servo", {"angle": a})
        wait_fresh(base, 1.0)
        fa = grab(base)
        api(base, "/api/servo", {"angle": b})
        wait_fresh(base, 1.0)
        fb = grab(base)
        dx, resp = shift(fa, fb)
        print(f"  servo {a}->{b}: image shift {dx:+.1f} px (confidence {resp:.2f})")
        if resp > 0.05:
            shifts.append(dx)
    api(base, "/api/servo", {"angle": 90})
    if not shifts:
        sys.exit("画面平移测不出来：取下模糊膜，对着有纹理的场景再试")
    dx = statistics.median(shifts)
    if abs(dx) < 2:
        sys.exit("画面几乎没动：舵机可能没转，或场景缺少纹理")
    width = grab(base).shape[1]
    hfov = width * abs(b - a) / abs(dx)
    pan_sign = 1 if dx < 0 else -1  # 视线向右转时景物在画面里向左移
    print(f"=> hfov ≈ {hfov:.1f} deg, pan_sign = {pan_sign:+d}")
    return {"hfov_deg": round(hfov, 1), "pan_sign": pan_sign}


def calib_rotate(base: str, hfov: float, ms: int = 250, n: int = 5) -> dict:
    api(base, "/api/servo", {"angle": 90})
    wait_fresh(base, 1.0)
    width = grab(base).shape[1]
    rates, signs = [], []
    for i in range(n):
        f0 = grab(base)
        api(base, "/api/pulse", {"motion": "rotate_right", "ms": ms})
        wait_fresh(base, ms / 1000 + 0.8)
        f1 = grab(base)
        dx, resp = shift(f0, f1)
        deg = abs(dx) * hfov / width
        print(f"  pulse {i + 1}: {ms} ms -> {deg:.1f} deg (confidence {resp:.2f})")
        if resp > 0.05:
            rates.append(deg / (ms / 1000))
            signs.append(1 if dx < 0 else -1)  # 右转指令让景物左移 = 视线向右 = +1
    if not rates:
        sys.exit("转角测不出来：对着 2 m 以外、有纹理的场景，取下模糊膜再试")
    rate = statistics.median(rates)
    spread = (max(rates) - min(rates)) / rate if len(rates) > 1 else 0
    rotate_sign = 1 if sum(signs) >= 0 else -1
    print(f"=> rotate_deg_per_s ≈ {rate:.0f} (spread {spread:.0%}), rotate_sign = {rotate_sign:+d}")
    return {"rotate_deg_per_s": round(rate, 1), "rotate_sign": rotate_sign}


def calib_detect(base: str, seconds: float = 20.0, min_conf: float = 0.45) -> dict:
    seen = hits = 0
    last = api(base, "/api/status")["detector"].get("processed", 0)
    t0 = time.time()
    while time.time() - t0 < seconds:
        time.sleep(0.05)
        det = api(base, "/api/status")["detector"]
        if det.get("processed", 0) != last:
            last = det["processed"]
            seen += 1
            hits += any(d["conf"] >= min_conf for d in det["detections"])
    if seen < 10:
        sys.exit("帧太少，检查视频流")
    rate = hits / seen
    print(f"=> detect_prob ≈ {rate:.2f} ({hits}/{seen} frames). 取多个距离和朝向里最低的值填进配置")
    return {"detect_prob": round(max(0.2, min(rate, 0.9)), 2)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["servo", "rotate", "detect"])
    ap.add_argument("--base", default="http://localhost:8080")
    ap.add_argument("--dry-run", action="store_true", help="只打印，不写 config/patrol.json")
    args = ap.parse_args()
    cfg = json.loads(CONFIG.read_text()) if CONFIG.exists() else {}
    if args.what == "servo":
        result = calib_servo(args.base)
    elif args.what == "rotate":
        result = calib_rotate(args.base, cfg.get("hfov_deg", 55.0))
    else:
        result = calib_detect(args.base)
    if not args.dry_run:
        cfg.update(result)
        CONFIG.parent.mkdir(exist_ok=True)
        CONFIG.write_text(json.dumps(cfg, indent=2) + "\n")
        print(f"已写入 {CONFIG.relative_to(ROOT)}，重启控制台服务后生效")


if __name__ == "__main__":
    main()
