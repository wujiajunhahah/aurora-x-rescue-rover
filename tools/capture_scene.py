"""采集场地素材：车不前进，只转摄像头舵机（可选原地转身），给可走区域感知调参、试深度模型用。

    cd "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car"
    ../.venv/bin/python tools/capture_scene.py                          # 交互：每个点位问一次
    ../.venv/bin/python tools/capture_scene.py --label desk --turns 4   # 不提问，原地转 4 个朝向拍

默认控制台以 --no-drive 启动：**任何车轮指令都会被拒绝**，只有舵机会动。
加 --turns N（N > 1）：每拍完一圈舵机，车身**原地**右转 360/N 度再拍；
只发原地旋转的短脉冲，从不前进后退。
每个角度等到画面真的变了再存 2 张。结果在 captures/scenes/<时间>/：
<点位>[_h<朝向>]_<film|nofilm>_s<舵机角度>_<n>.jpg + meta.json。
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from real_car_session import PY, ROOT, api, free_port, preflight, wait_until  # noqa: E402

SWEEP = range(-90, 91, 15)  # 相对舵机中心的角度；超出舵机 35°~145° 的去掉（不重复拍限位）
HINT = "例：桌腿 / 椅子 / 柜子 / 电线 / 空地"


def fetch_jpeg(base: str) -> bytes:
    import urllib.request

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(base + "/api/frame.jpg", timeout=5) as r:
        return r.read()


def gray_small(jpeg: bytes):
    import cv2
    import numpy as np

    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
    return cv2.resize(img, (32, 24), interpolation=cv2.INTER_AREA).astype("float32")


def changed(a: bytes, b: bytes) -> bool:
    return bool(abs(gray_small(a) - gray_small(b)).mean() > 3.0)


def fresh_after_move(base: str, before: bytes, timeout: float = 2.5) -> bytes:
    """动过之后：等画面和动之前不一样了才算新的（画面会卡顿后成串到达）。"""
    t0 = time.time()
    jpeg = before
    while time.time() - t0 < timeout:
        time.sleep(0.15)
        jpeg = fetch_jpeg(base)
        if changed(jpeg, before):
            time.sleep(0.3)  # 舵机可能还在晃：再等一下拿稳定的
            return fetch_jpeg(base)
    return jpeg  # 画面没变（场景太单调或没动）：照样存，meta 里标出来


def shoot(base: str, out: Path, meta: dict, label: str, film: str, angles, cfg: dict) -> None:
    """舵机从左到右停每个角度，各存 2 张。"""
    center = cfg["servo_center"]
    prev = fetch_jpeg(base)
    for angle in angles:
        api(base, "/api/servo", {"angle": angle})
        jpeg = fresh_after_move(base, prev)
        moved = changed(jpeg, prev)
        for n in (1, 2):
            name = f"{label}_{film}_s{angle:03d}_{n}.jpg"
            (out / name).write_bytes(jpeg if n == 1 else fetch_jpeg(base))
            meta["shots"].append(
                {
                    "file": name,
                    "spot": label,
                    "film": film,
                    "servo": angle,
                    "pan_deg": cfg["pan_sign"] * (angle - center),
                    "changed": moved,
                }
            )
        prev = jpeg
        print(f"    舵机 {angle:3d}°{'' if moved else '（画面没变）'}", flush=True)
    api(base, "/api/servo", {"angle": center})


def turn_in_place(base: str, deg: float, rate: float) -> None:
    """原地右转 deg 度：分成每段 ≤ 30° 的短脉冲，每段转完等车停稳。"""
    left = deg
    while left > 1:
        step = min(30.0, left)
        api(base, "/api/pulse", {"motion": "rotate_right", "ms": int(step / rate * 1000)})
        time.sleep(step / rate + 0.6)
        left -= step


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mock", action="store_true", help="用模拟器演练")
    ap.add_argument("--yes", action="store_true", help="不等回车（演练用）")
    ap.add_argument("--spots", type=int, default=5)
    ap.add_argument("--label", help="只拍一个点位、不提问：这个点位叫什么（Claude 代拍用）")
    ap.add_argument("--film", choices=["film", "nofilm"], default="nofilm", help="配合 --label")
    ap.add_argument(
        "--turns", type=int, default=1, help="原地转几个朝向拍（4 = 每 90° 一次）；1 = 车不动"
    )
    ap.add_argument("--out", help="结果放这个目录（一键离线会话用）")
    a = ap.parse_args()

    out = Path(a.out) if a.out else ROOT / "captures" / "scenes" / time.strftime("%Y%m%d_%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    if not a.mock:
        print("\n".join(preflight()))
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    drive = [] if a.turns > 1 else ["--no-drive"]  # 要原地转才允许车轮动
    cmd = [PY, "-m", "search_car.server", *drive, "--detector", "none", "--port", str(port)]
    cmd += ["--host", "127.0.0.1"] + (["--mock"] if a.mock else [])
    log = open(out / "console_stdout.txt", "w")  # noqa: SIM115
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    meta: dict = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "turns": a.turns, "shots": []}
    try:
        st = wait_until(
            lambda: (s := api(base, "/api/status")) and s["stream"]["connected"] and s, 30
        )
        if not st:
            raise SystemExit("控制台起来了但没有画面：看 console_stdout.txt")
        cfg = st["patrol_config"]
        center, hfov = cfg["servo_center"], cfg["hfov_deg"]
        meta.update(servo_center=center, hfov_deg=hfov, pan_sign=cfg["pan_sign"])
        mode = "车轮已禁用，只动舵机" if a.turns <= 1 else f"原地转 {a.turns} 个朝向，不前进"
        print(f"控制台 {base}（{mode}）· 舵机中心 {center}° · 视场角 {hfov}°")
        angles = sorted({max(35, min(145, center + off)) for off in SWEEP})
        rate = float(cfg.get("rotate_deg_per_s", 200.0))
        for k in range(1, (1 if a.label else a.spots) + 1):
            label, film = a.label or f"spot{k}", a.film
            if not a.yes and not a.label:
                prompt = f"\n点位 {k}/{a.spots}：放好车，输入这里有什么（{HINT}，回车 = spot{k}）："
                label = input(prompt).strip() or label
                ans = input("    装了模糊膜吗？[y/N]：").strip().lower()
                film = "film" if ans.startswith("y") else "nofilm"
            label = "".join(ch if ch.isalnum() else "_" for ch in label)
            for turn in range(max(1, a.turns)):
                if turn:
                    turn_in_place(base, 360.0 / a.turns, rate)
                    print(
                        f"  朝向 {turn + 1}/{a.turns}（约 {turn * 360 / a.turns:.0f}°）", flush=True
                    )
                tag = f"{label}_h{turn * 360 // max(1, a.turns):03d}" if a.turns > 1 else label
                shoot(base, out, meta, tag, film, angles, cfg)
    except KeyboardInterrupt:
        print("\n  Ctrl+C：结束采集（停车）")
        try:
            api(base, "/api/estop", {})
        except OSError:
            pass
    finally:
        (out / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False))
        proc.send_signal(signal.SIGINT)  # 控制台收尾时会先发停车
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        print(f"\n素材在 {out.relative_to(ROOT)}/（{len(meta['shots'])} 张）")


if __name__ == "__main__":
    main()
