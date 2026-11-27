"""巡检参数标定：用摄像头自己测视场角、舵机方向、原地转速，以及检测器的单帧检测率。

舵机和转向标定已并进控制台：第一次点 Start 巡检时自动先做，
或在 Sensors → Preflight 点 Calibrate now。
这个脚本只是命令行入口（先启动控制台服务，真机或 --mock）：
    ../.venv/bin/python tools/calibrate_camera.py auto     # 舵机 + 原地左右小转，立即生效
    ../.venv/bin/python tools/calibrate_camera.py detect   # 单帧检测率（目标放在 1~3 m，持续 20 s）

原理：相邻两张画面的整体平移用相位相关（cv2.phaseCorrelate）求出。
舵机转 Δ 度、画面平移 dx 像素，则 每像素角度 = Δ/dx，视场角 = 画面宽度 × 每像素角度。
标定时建议**取下模糊膜**，对着有纹理且 2 m 以外的场景。
"""

from __future__ import annotations

import argparse
import json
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


def calib_auto(base: str) -> dict:
    """舵机 + 转向标定由控制台服务完成（src/search_car/calibrate.py），这里只是触发并等结果。"""
    r = api(base, "/api/calibrate", {})
    if not r.get("ok"):
        sys.exit(f"无法开始标定：{r.get('error', '已经在标定')}")
    while True:
        time.sleep(0.5)
        c = api(base, "/api/status")["calibration"]
        if c["state"] != "running":
            break
        print(f"  measuring {c['step']}…")
    print(f"=> {c['state']}: {c['result']} {c['error']}")
    return {}  # 服务端已写入 config/patrol.json 并立即生效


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
    ap.add_argument("what", choices=["auto", "servo", "rotate", "detect"])
    ap.add_argument("--base", default="http://localhost:8080")
    ap.add_argument(
        "--dry-run", action="store_true", help="detect：只打印，不写 config/patrol.json"
    )
    args = ap.parse_args()
    if args.what != "detect":  # servo / rotate 合并成一次自动标定（舵机 → 原地左右小转）
        calib_auto(args.base)
        return
    result = calib_detect(args.base)
    if not args.dry_run:
        cfg = json.loads(CONFIG.read_text()) if CONFIG.exists() else {}
        cfg.update(result)
        CONFIG.parent.mkdir(exist_ok=True)
        CONFIG.write_text(json.dumps(cfg, indent=2) + "\n")
        print(f"已写入 {CONFIG.relative_to(ROOT)}，重启控制台服务后生效")


if __name__ == "__main__":
    main()
