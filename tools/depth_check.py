"""深度感知静态验收（车不动）：在已知距离摆障碍物，对比深度法给出的距离，并顺手标定地面几何。

    cd "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car"
    ../.venv/bin/python tools/depth_check.py

控制台以 --no-drive 启动（车轮指令全部拒绝），舵机回正。每一轮：
1. 在车**正前方**摆一个障碍物（纸箱、柜子、椅子脚都行），
2. 用卷尺量**摄像头镜头正下方到障碍物底边**的水平距离，输入厘米数（回车结束），
3. 工具取 3 张新画面跑深度法，取正前方 ±8° 内最近的距离，和卷尺比。
建议量 4~6 个距离：25、40、60、80、100 cm 左右。
结束时用「底边所在行 v = v₀ + h·f/d」拟合地平线行 v₀ 和等效高度 h，给出写进配置的建议值。
结果在 captures/depth_check/<时间>/：每轮的画面 + 叠加图、results.json。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from real_car_session import PY, ROOT, api, free_port, preflight, wait_until  # noqa: E402

from search_car.nav.depth import DepthConfig, DepthModel  # noqa: E402

CENTER_DEG = 8.0  # 只看正前方 ±8°


def fetch_frame(base: str):
    import urllib.request

    import cv2
    import numpy as np

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(base + "/api/frame.jpg", timeout=5) as r:
        return cv2.imdecode(np.frombuffer(r.read(), np.uint8), cv2.IMREAD_COLOR)


def measure(base: str, model: DepthModel, n: int = 3) -> tuple[float, object]:
    """取 n 张新画面，返回正前方最近距离的中位数和最后一帧（画叠加图用）。"""
    ds, frame = [], None
    for _ in range(n):
        time.sleep(0.4)
        frame = fetch_frame(base)
        fs = model.estimate(frame)
        ds.append(min(d for b, d in fs.items() if abs(b) <= CENTER_DEG))
    return sorted(ds)[len(ds) // 2], frame


def fit_ground(rows: list[dict], f: float) -> tuple[float, float] | None:
    """用 v = v0 + (h·f) / d 拟合 v0 和 h（至少 2 个距离）。"""
    pts = [(1.0 / r["true_m"], r["row"]) for r in rows if r.get("row") is not None]
    if len(pts) < 2:
        return None
    xs, ys = zip(*pts)
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx <= 0:
        return None
    k = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx  # = h·f
    return my - k * mx, k / f


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mock", action="store_true", help="用模拟器演练（距离用 --dists 假装量过）")
    ap.add_argument("--dists", default="", help="演练用：逗号分隔的厘米数，不提问")
    ap.add_argument("--out", help="结果放这个目录（一键离线会话用）")
    a = ap.parse_args()

    out = (
        Path(a.out) if a.out else ROOT / "captures" / "depth_check" / time.strftime("%Y%m%d_%H%M%S")
    )
    out.mkdir(parents=True, exist_ok=True)
    if not a.mock:
        print("\n".join(preflight()))
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    cmd = [PY, "-m", "search_car.server", "--no-drive", "--detector", "none", "--port", str(port)]
    cmd += ["--host", "127.0.0.1"] + (["--mock"] if a.mock else [])
    log = open(out / "console_stdout.txt", "w")  # noqa: SIM115
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    rows: list[dict] = []
    try:
        st = wait_until(
            lambda: (s := api(base, "/api/status")) and s["stream"]["connected"] and s, 30
        )
        if not st:
            raise SystemExit("控制台起来了但没有画面：看 console_stdout.txt")
        cfg = st["patrol_config"]
        api(base, "/api/servo", {"angle": cfg["servo_center"]})
        dcfg = DepthConfig(hfov_deg=cfg["hfov_deg"])
        model = DepthModel(dcfg)
        print(
            f"控制台 {base}（车轮已禁用）· 舵机回正 {cfg['servo_center']}° · 加载深度模型…",
            flush=True,
        )
        model.estimate(fetch_frame(base))  # 预热
        queue = [float(x) for x in a.dists.split(",") if x.strip()]  # 演练：不提问
        k = 0
        while True:
            k += 1
            if a.dists:
                if not queue:
                    break
                true_cm = queue.pop(0)
            else:
                prompt = f"\n第 {k} 个：车正前方摆好障碍物，输入卷尺量的距离 cm（回车结束）："
                ans = input(prompt).strip()
                if not ans:
                    break
                true_cm = float(ans)
            est, frame = measure(base, model)
            import cv2

            hh, ww = frame.shape[:2]
            f = (ww / 2) / math.tan(math.radians(dcfg.hfov_deg / 2))
            v0 = hh / 2 if dcfg.horizon_row is None else dcfg.horizon_row
            row = v0 + dcfg.cam_height_m * f / est if est < dcfg.max_range_m - 0.01 else None
            vis = frame.copy()
            vis[model.last_obstacle] = (vis[model.last_obstacle] * 0.5).astype("uint8")
            if row is not None:
                cv2.line(vis, (0, int(row)), (ww - 1, int(row)), (0, 255, 255), 1)
            cv2.imwrite(str(out / f"{k:02d}_{int(true_cm)}cm.jpg"), vis)
            err = est * 100 - true_cm
            rows.append({"true_m": true_cm / 100, "est_m": round(est, 3), "row": row})
            print(
                f"    卷尺 {true_cm:.0f} cm · 深度法 {est * 100:.0f} cm · 误差 {err:+.0f} cm",
                flush=True,
            )
    except KeyboardInterrupt:
        print("\n  Ctrl+C：结束")
    finally:
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
    if rows:
        print("\n卷尺 cm | 深度法 cm | 误差 cm")
        for r in rows:
            t, e = r["true_m"] * 100, r["est_m"] * 100
            print(f"{t:7.0f} | {e:9.0f} | {e - t:+7.0f}")
        fit = fit_ground(rows, 160 / math.tan(math.radians(61.3 / 2)))
        if fit:
            v0, h = fit
            print(f"\n拟合地面几何：地平线行 v₀ = {v0:.1f}，等效摄像头高 h = {h * 100:.1f} cm")
            print("（和默认 v₀ = 120、h = 10 cm 差得多，就写进 DepthConfig）")
        (out / "results.json").write_text(json.dumps({"rows": rows, "fit": fit}, indent=2))
    print(f"结果在 {out.relative_to(ROOT)}/")


if __name__ == "__main__":
    main()
