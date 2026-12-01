"""找人偶：唯一的指令。三个阶段一步一步来，路径一样，只差「怎么挪到下一个地方」。

    "/Users/wujiajun/Downloads/TLE- PD/.venv/bin/python" "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car/tools/find.py" --stage 1
    ... find.py --stage 2            # 走着找：每个地方扫满一圈，没有就直走 1 m（边走边扫）再扫
    ... find.py --stage 3            # 避障找：同 2，直走换成固件避障巡航
    ... find.py --stage 2 --leg 0.8  # 每段走多远
    ... find.py --mock               # 模拟器

stage 1 原地找：原地把所有方向扫全（4 个视点 × 车身每次 90°），看到 → 对准 → 靠近 → 停车。
每一轮：回车开始 / q 结束；Ctrl+C = 急停。每轮自动录像，记进 captures/experiments/LOG.md（一轮一行）。
电脑连 Yahboom_ESP32_WIFI，先退出 FlClash。逻辑在 src/search_car/roam.py（网页控制台用同一套）。
"""

# ruff: noqa: E501  命令行示例和中文说明不拆行
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from search_car import explog  # noqa: E402
from search_car.console_client import (  # noqa: E402
    ROOT,
    api,
    preflight,
    start_console,
    stop_console,
    wait_for_detector,
    wait_for_stream,
)
from search_car.roam import STAGES, Roam  # noqa: E402
from search_car.settings import load_roam_config  # noqa: E402

TARGET = "mannequin-cv"  # 只找装膜人偶


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--stage", type=int, choices=(1, 2, 3), default=1)
    ap.add_argument("--leg", type=float, default=1.0, help="stage 2/3：两个扫描点之间走多远（米）")
    ap.add_argument("--seconds", type=float, default=300, help="一轮最多多久")
    ap.add_argument("--wall", type=int, default=0, help="stage 3 虚拟墙灵敏度（贴了胶带再开）")
    ap.add_argument("--mock", action="store_true", help="模拟器")
    a = ap.parse_args()

    out = ROOT / "captures" / "sessions" / time.strftime(f"find_s{a.stage}_%Y%m%d_%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    print(f"stage {a.stage}：{STAGES[a.stage]}　记录在 {out.relative_to(ROOT)}/")
    if not a.mock:
        print("\n".join(preflight()))
    proc, base = start_console(out / "console_stdout.txt", "--target", TARGET, "--log", mock=a.mock)
    try:
        print("等控制台连上小车画面…", flush=True)
        if not wait_for_stream(base):
            raise SystemExit(f"控制台没画面：看 {out.relative_to(ROOT)}/console_stdout.txt")
        print("等检测模型…", flush=True)
        if wait_for_detector(base) != "ready":
            raise SystemExit("检测模型没加载好")
        print(f"控制台 {base}（浏览器打开能看画面和状态）")
        k = 0
        while True:
            k += 1
            ans = (
                input(f"\n>>> 第 {k} 轮：人偶装膜放好、车放起点，人站开。回车开始 · q 结束：")
                .strip()
                .lower()
            )
            if ans.startswith("q"):
                break
            api(base, "/api/reset", {})  # 上一轮急停过：人已确认安全才走到这里
            d = out / f"{k:02d}"
            cfg = load_roam_config(
                TARGET, stage=a.stage, leg_m=a.leg, seconds=a.seconds, wall=a.wall
            )
            roam = Roam(
                base, cfg, d / "frames", on_event=lambda line: print(f"    {line}", flush=True)
            )
            try:
                r = roam.run()
            except KeyboardInterrupt:
                api(base, "/api/estop", {})
                print("\n  Ctrl+C：已急停")
                r = roam.res
                r.result, r.stop_reason = "INTERRUPTED", "Ctrl+C"
            d.mkdir(parents=True, exist_ok=True)
            (d / "events.txt").write_text("\n".join(r.events))
            arrived = input("    车真的停在人偶前面？[y/N]：").strip().lower().startswith("y")
            note = input("    看到什么随手记一句（回车跳过）：").strip()
            n = explog.record(
                "find.py",
                TARGET,
                r.result or "STOPPED",
                r.seconds,
                d,
                video=r.video,
                found_s=r.found_s,
                note=note,
                stage=a.stage,
                really_arrived=arrived,
                stations=r.stations,
                turns=r.turns,
            )
            seen = f"{r.found_s} s 看到人偶" if r.found_s is not None else "没看到人偶"
            print(
                f"    {r.result or 'STOPPED'} · {r.seconds} s · {seen} · 实验总表第 {n} 行（captures/experiments/LOG.md）"
            )
    except KeyboardInterrupt:
        print("\n结束")
    finally:
        try:
            api(base, "/api/estop", {})
        except OSError:
            pass
        stop_console(proc)  # 控制台收尾会再发停车


if __name__ == "__main__":
    main()
