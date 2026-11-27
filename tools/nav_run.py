"""在控制台上跑导航任务（站点式搜索，范围默认以起点为中心 3 m × 3 m）：模拟器演练，或真车。

    cd "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car"
    ../.venv/bin/python tools/nav_run.py                          # 控制台模拟器演练
    ../.venv/bin/python tools/nav_run.py --real --target mannequin-cv --budget-min 3

真车模式会先问一次「车周围安全吗」；任何时候 Ctrl+C / 出错都会急停。
可走区域感知用 --perceive 选：
- depth（默认）：单目深度 Depth-Anything-V2-Small + 地面平面（首次运行下载约 99 MB 到本机缓存）；
- floor：地面颜色分割（办公室里不可靠，见 docs/history）；
- open：假设前方全空，只用于架空车轮测试指令链路，**不能放在地上跑**。
"""

from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from real_car_session import PY, ROOT, api, free_port, preflight, wait_until  # noqa: E402

from search_car.nav.area import Area  # noqa: E402
from search_car.nav.console_robot import ConsoleRobot, ConsoleRobotConfig  # noqa: E402
from search_car.nav.mission import Mission, MissionConfig  # noqa: E402
from search_car.nav.types import FreeSpace  # noqa: E402


def make_perceive(kind: str, hfov: float):
    if kind == "depth":
        from search_car.nav.depth import DepthConfig, DepthModel

        return DepthModel(DepthConfig(hfov_deg=hfov)).estimate
    if kind == "open":
        n = 31
        fs = FreeSpace(tuple(-hfov / 2 + hfov * k / (n - 1) for k in range(n)), (2.0,) * n, 2.0)
        return lambda frame: fs
    from search_car.nav.floor import FloorConfig, FloorModel

    model = FloorModel(FloorConfig(hfov_deg=hfov))
    return model.estimate


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", action="store_true", help="真车（默认用控制台模拟器）")
    ap.add_argument("--target", default="mannequin-cv")
    ap.add_argument("--budget-min", type=float, default=3.0)
    ap.add_argument("--area", default="square:3")
    ap.add_argument("--perceive", choices=["depth", "floor", "open"], default="depth")
    a = ap.parse_args()

    out = ROOT / "captures" / "nav" / time.strftime("%Y%m%d_%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    if a.real:
        print("\n".join(preflight()))
        if (
            input(
                "\n车周围 1.5 m 内没有人和易碎物、车在地上（或车轮架空）？输入 yes 开始："
            ).strip()
            != "yes"
        ):
            raise SystemExit("没有开始")
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    cmd = [
        PY,
        "-m",
        "search_car.server",
        "--target",
        a.target,
        "--port",
        str(port),
        "--host",
        "127.0.0.1",
    ]
    cmd += [] if a.real else ["--mock", "--log"]
    log = open(out / "console_stdout.txt", "w")  # noqa: SIM115
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    robot = None
    try:
        st = wait_until(
            lambda: (s := api(base, "/api/status")) and s["stream"]["connected"] and s, 30
        )
        if not st:
            raise SystemExit("控制台起来了但没有画面：看 console_stdout.txt")
        wait_until(
            lambda: api(base, "/api/status")["detector"]["state"] in ("ready", "failed"), 120
        )
        hfov = st["patrol_config"]["hfov_deg"]
        robot = ConsoleRobot(base, make_perceive(a.perceive, hfov), ConsoleRobotConfig())
        cfg = MissionConfig(budget_s=a.budget_min * 60, area=Area.parse(a.area))
        print(f"控制台 {base} · {'真车' if a.real else '模拟器'} · 目标 {a.target} · 范围 {a.area}")
        r = Mission(robot, cfg).run()
        print("\n".join(r.events[-15:]))
        res = "找到" if r.found else "没找到"
        print(f"\n结果：{res} · {r.seconds:.0f} s · 站点 {r.stations} · 被拦 {r.blocked_stops}")
        (out / "events.txt").write_text("\n".join(r.events + robot.log))
    except KeyboardInterrupt:
        print("\n  Ctrl+C：急停")
        if robot:
            robot.stop()
    except Exception:
        if robot:
            robot.stop()
        raise
    finally:
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        print(f"记录在 {out.relative_to(ROOT)}/")


if __name__ == "__main__":
    main()
