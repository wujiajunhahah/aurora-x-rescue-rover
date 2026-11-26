"""真车运动曲线测量：不同脉冲时长下车身实际转了多少度、前进时画面怎么变。对齐仿真和默认参数用。

先启动控制台服务（真车），车放在地上、周围 1 m 内没有障碍、摄像头对着有纹理的场景，再运行：
    ../.venv/bin/python tools/motion_profile.py            # 转动 + 前进
    ../.venv/bin/python tools/motion_profile.py --rotate   # 只测原地转动（不前后走）

转动：每种时长先右转再左转（转完车头大致回到原位），用画面整体平移（相位相关）测出实际转角，
拟合「转角 = 转速 × (时长 - 死区)」。前进：每次前进后退回同样时长，记录画面变化和扩展焦点。
结果打印成表，并写入 captures/motion/motion_<时间>.json。Ctrl+C 随时停车。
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
sys.path.insert(0, str(ROOT / "src"))

from search_car.egomotion import focus_of_expansion, image_change, image_shift  # noqa: E402

ROTATE_MS = (60, 80, 100, 130, 160, 200, 250)
FORWARD_MS = (100, 150, 200, 300)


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


def fresh_gray(base: str, settle: float):
    """等动作稳定，再取一张检测线程之后才处理到的新画面（灰度）。"""
    import cv2
    import numpy as np

    time.sleep(settle)
    seen = api(base, "/api/status")["detector"].get("processed", 0)
    t0 = time.time()
    while time.time() - t0 < 2.0:
        time.sleep(0.05)
        if api(base, "/api/status")["detector"].get("processed", 0) != seen:
            break
    raw = api(base, "/api/frame.jpg")
    return cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_GRAYSCALE).astype("float32")


def pulse(base: str, motion: str, ms: int) -> None:
    r = api(base, "/api/pulse", {"motion": motion, "ms": ms})
    if not r.get("ok"):
        raise SystemExit(f"pulse refused: {r}")


def measure_rotation(base: str, hfov: float, repeats: int) -> list[dict]:
    rows = []
    prev = fresh_gray(base, 0.8)
    for ms in ROTATE_MS:
        for _ in range(repeats):
            for motion in ("rotate_right", "rotate_left"):
                pulse(base, motion, ms)
                cur = fresh_gray(base, ms / 1000 + 0.8)
                dx, conf = image_shift(prev, cur)
                deg = abs(dx) * hfov / cur.shape[1]
                change = image_change(prev, cur)
                ok = conf > 0.05 and deg <= 30
                rows.append(
                    {
                        "ms": ms,
                        "motion": motion,
                        "deg": round(deg, 1),
                        "conf": round(conf, 2),
                        "change": round(change, 3),
                        "measurable": ok,
                        "dir_ok": (dx < 0) == (motion == "rotate_right"),  # 右转时景物应左移
                    }
                )
                tag = "" if ok else "  (not measurable: too far or low texture)"
                print(f"  rotate {ms:3d} ms {motion[7:]:5}: {deg:5.1f} deg  conf {conf:.2f}{tag}")
                prev = cur
    return rows


def fit_rotation(rows: list[dict]) -> dict:
    """用测得准的点拟合 转角 = 转速 × (时长 - 死区)。"""
    pts = [(r["ms"] / 1000, r["deg"]) for r in rows if r["measurable"] and r["deg"] >= 1.0]
    out: dict = {"points": len(pts)}
    by_ms: dict[int, list[float]] = {}
    for r in rows:
        if r["measurable"]:
            by_ms.setdefault(r["ms"], []).append(r["deg"])
    out["median_deg_by_ms"] = {
        ms: round(statistics.median(v), 1) for ms, v in sorted(by_ms.items())
    }
    if len(pts) >= 3 and len({x for x, _ in pts}) >= 2:
        xs, ys = zip(*pts)
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        sxx = sum((x - mx) ** 2 for x in xs)
        rate = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
        intercept = my - rate * mx
        out.update(
            rate_deg_s=round(rate, 1),
            intercept_deg=round(intercept, 1),
            dead_ms=round(-intercept / rate * 1000) if rate > 0 and intercept < 0 else 0,
        )
    moved = [r for r in rows if r["change"] >= 0.01]
    out["direction_consistent"] = all(
        r["dir_ok"] for r in rows if r["measurable"] and r["deg"] >= 2
    )
    out["min_ms_that_moves"] = min((r["ms"] for r in moved), default=None)
    return out


def measure_forward(base: str, hfov: float) -> list[dict]:
    rows = []
    for ms in FORWARD_MS:
        before = fresh_gray(base, 0.6)
        pulse(base, "forward", ms)
        after = fresh_gray(base, ms / 1000 + 0.8)
        pulse(base, "backward", ms)  # 退回原位
        back = fresh_gray(base, ms / 1000 + 0.8)
        foe = focus_of_expansion(before, after)
        row = {
            "ms": ms,
            "change": round(image_change(before, after), 3),
            "return_change": round(
                image_change(before, back), 3
            ),  # 退回后与出发时的差（越小越回到原位）
            "foe_x_deg": None if foe is None else round((foe.x / before.shape[1] - 0.5) * hfov, 1),
            "foe_spread_deg": None if foe is None else round(foe.spread_deg, 1),
            "expanding": None if foe is None else foe.expanding,
        }
        rows.append(row)
        print(
            f"  forward {ms:3d} ms: change {row['change']:.3f}  heading {row['foe_x_deg']} deg  "
            f"spread {row['foe_spread_deg']}  back-to-start diff {row['return_change']:.3f}"
        )
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8080")
    ap.add_argument("--rotate", action="store_true", help="只测原地转动")
    ap.add_argument("--repeats", type=int, default=2)
    args = ap.parse_args()

    st = api(args.base, "/api/status")
    if st.get("mock"):
        print("note: console is running the simulator")
    if st["control"]["estopped"]:
        sys.exit("emergency stop is active: release it first")
    if st.get("net_warning"):
        sys.exit(st["net_warning"])
    cfg = st["patrol_config"]
    hfov, center = cfg["hfov_deg"], cfg.get("servo_center", 90)
    result = {
        "started": time.strftime("%Y-%m-%d %H:%M:%S"),
        "hfov_deg": hfov,
        "servo_center": center,
        "link_latency_ms": st["link"].get("latency_ms"),
        "video_fps": st["stream"].get("fps"),
    }
    lat, fps = result["link_latency_ms"], result["video_fps"]
    print(f"hfov {hfov} deg, servo center {center}, link {lat} ms, video {fps} fps")
    api(args.base, "/api/servo", {"angle": center})
    try:
        print("rotation curve:")
        result["rotation"] = measure_rotation(args.base, hfov, args.repeats)
        result["rotation_fit"] = fit_rotation(result["rotation"])
        print("  fit:", result["rotation_fit"])
        if not args.rotate:
            print("forward:")
            result["forward"] = measure_forward(args.base, hfov)
    finally:
        api(args.base, "/api/release", {})
    out = ROOT / "captures" / "motion" / time.strftime("motion_%Y%m%d_%H%M%S.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False))
    print(f"saved {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
