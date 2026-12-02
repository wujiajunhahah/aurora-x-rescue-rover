"""找人偶：唯一的指令。三个阶段一步一步来，路径一样，只差「怎么挪到下一个地方」。

    "/Users/wujiajun/Downloads/TLE- PD/.venv/bin/python" "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car/tools/find.py" --stage 1
    ... find.py --stage 2              # 走着找：一个地方扫满一整圈，没有就走一段（边走边扫）再扫，扩展方形绕着起点
    ... find.py --stage 3              # 避障找：固件避障巡航一直走，同时扫描识别，认出就停下靠近（D-052）
    ... find.py --stage 1 --calibrate  # 充完电 / 换了地面：先重新标定转速（回车后车原地小转几下；转角准，90° 才是 90°）
    ... find.py --mock --yes --stage 2 # 模拟器演练一轮，不提问（不记进实验总表）

stage 1 原地找：原地把所有方向扫全（4 个视点铺满舵机 35°~145°，每处约 168° 宽 × 车身每次 90°），看到 → 对准 → 靠近 → 停车。
stage 2 / 3：扫描点在起点和它四周 ±leg 的四个角（扩展方形，area 封顶），3×3 m 里任何一点离某个扫描点都 ≤ 1.1 m。
每一轮：回车开始 / q 结束；Ctrl+C = 停车（控制台跟着退出，这一轮照样问、照样记，然后结束）。每轮自动录像；
跑完问你：真到了没有、车头离人偶几 cm、（stage 3）碰了几次、一句备注，一起记进 captures/experiments/LOG.md（一轮一行）。
电脑连 Yahboom_ESP32_WIFI（FlClash 开着没关系）。逻辑在 src/search_car/roam.py（网页控制台用同一套）。
"""

# ruff: noqa: E501  命令行示例和中文说明不拆行
from __future__ import annotations

import argparse
import json
import subprocess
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
    wait_until,
)
from search_car.roam import STAGES, Roam  # noqa: E402
from search_car.settings import load_roam_config  # noqa: E402
from search_car.targets import DEMO_TARGET, get_target, weights_path  # noqa: E402


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--stage", type=int, choices=(1, 2, 3), default=1)
    ap.add_argument(
        "--target", default=DEMO_TARGET, help=f"config/targets.json 里的目标（默认 {DEMO_TARGET}）"
    )
    ap.add_argument("--leg", type=float, default=0.75, help="stage 2/3：扩展方形的第一段多长（米）")
    ap.add_argument(
        "--area", type=float, default=3.0, help="stage 2/3：搜索范围边长（米，以起点为中心）"
    )
    ap.add_argument("--seconds", type=float, default=300, help="一轮最多多久")
    ap.add_argument("--wall", type=int, default=0, help="stage 3 胶带虚拟墙灵敏度（默认 0 = 关；场地用真墙围住就不用）")
    ap.add_argument("--rounds", type=int, default=0, help="跑几轮就结束（0 = 一直到按 q）")
    ap.add_argument(
        "--calibrate", action="store_true", help="开始前重新标定转速（车会原地小转几下）"
    )
    ap.add_argument("--mock", action="store_true", help="模拟器")
    ap.add_argument("--yes", action="store_true", help="不提问（只配合 --mock，演练用）")
    a = ap.parse_args()
    if a.yes and not a.mock:
        raise SystemExit("--yes 只能配合 --mock：真车每一轮都要人确认安全")
    if a.yes and not a.rounds:
        a.rounds = 1
    w = weights_path(get_target(a.target))
    if not a.mock and not w.exists():  # 模拟器用模拟检测器，不要权重
        raise SystemExit(
            f"缺 models/{w.name}（新训练的权重不入库）：从训练它的电脑拷一份到 models/，"
            "或者先用 --target mannequin-cv"
        )
    return a


def calibrate(base: str) -> None:
    print("  标定转速（车会原地小转几下）…", flush=True)
    if not api(base, "/api/calibrate", {}).get("ok"):
        raise SystemExit("控制台拒绝标定（急停中？）")
    wait_until(lambda: api(base, "/api/status")["calibration"]["state"] != "running", 120)
    cal = api(base, "/api/status")["calibration"]
    print(f"  标定：{cal['state']} {cal.get('result') or ''} {cal.get('error') or ''}".rstrip())
    if cal["state"] != "done":
        print(calibration_hint(cal.get("error") or ""))


def calibration_hint(error: str, path: Path = ROOT / "config" / "patrol.json") -> str:
    """标定没成功时说清楚：为什么、这次用的是什么值、下次怎么标得成。"""
    saved = json.loads(path.read_text()) if path.exists() else {}
    why = "画面纹理太少（装了膜、或车头对着白墙 / 家具特写）" if "texture" in error else error
    return (
        f"  标定没成功：{why}。这次沿用 config/patrol.json："
        f"转速 {saved.get('rotate_deg_per_s', '?')}°/s、舵机中心 {saved.get('servo_center', '?')}°\n"
        "  想重标：车头对着东西多的方向（书架、桌椅一片），或者装膜之前标一次"
    )


def ask_number(prompt: str, default: float | None = None, ask=input) -> float | None:
    """问一个数：回车 = default；填的不是数字就再问。整数存整数（表里好看）。"""
    while True:
        s = ask(prompt).strip()
        if not s:
            return default
        try:
            v = float(s)
        except ValueError:
            print("    要填数字（回车跳过）")
            continue
        return int(v) if v.is_integer() else v


def ask_round(stage: int, ask=input) -> dict:
    """每轮跑完问现场的人：真到了没有、车头离人偶几 cm（到了才问）、碰了几次（stage 3 才问）、一句备注。"""
    arrived = ask("    车真的停在人偶前面？[y/N]：").strip().lower().startswith("y")
    stop_cm = ask_number("    车头离人偶几 cm（卷尺量，回车跳过）：", ask=ask) if arrived else None
    bumps = ask_number("    车身碰到东西几次（回车 = 0）：", 0, ask=ask) if stage == 3 else None
    note = ask("    看到什么随手记一句（回车跳过）：").strip()
    return {"arrived": arrived, "stop_cm": stop_cm, "bumps": bumps, "note": note}


def estop(base: str) -> None:
    """补发急停。终端里的 Ctrl+C 会同时发给控制台（同一个进程组）：它收尾时自己停车，可能已经退出了。"""
    try:
        api(base, "/api/estop", {})
    except OSError:
        pass


def one_round(a: argparse.Namespace, base: str, d: Path) -> str:
    """跑一轮、记一行实验总表；返回这一轮的结果。"""
    api(base, "/api/reset", {})  # 上一轮急停过：人已确认安全才走到这里
    cfg = load_roam_config(
        a.target,
        calibrated=not a.mock,
        stage=a.stage,
        leg_m=a.leg,
        area_m=a.area,
        seconds=a.seconds,
        wall=a.wall,
    )
    roam = Roam(base, cfg, d / "frames", on_event=lambda line: print(f"    {line}", flush=True))
    try:
        r = roam.run()
    except KeyboardInterrupt:
        estop(base)
        print("\n  Ctrl+C：已停车")
        r = roam.res
        r.result, r.stop_reason = "INTERRUPTED", "Ctrl+C"
    d.mkdir(parents=True, exist_ok=True)
    (d / "events.txt").write_text("\n".join(r.events))
    seen = f"{r.found_s} s 看到" if r.found_s is not None else "没看到"
    print(f"    {r.result or 'STOPPED'} · {r.seconds} s · {seen} · 扫了 {r.stations} 个地方")
    if a.mock:  # 演练不记进实验总表
        return r.result
    q = ask_round(a.stage)
    n = explog.record(
        "find.py",
        a.target,
        r.result or "STOPPED",
        r.seconds,
        d,
        video=r.video,
        found_s=r.found_s,
        bumps=q["bumps"],
        note=q["note"],
        stage=a.stage,
        arrived=q["arrived"],
        stop_cm=q["stop_cm"],
        stations=r.stations,
        turns=r.turns,
    )
    print(f"    实验总表第 {n} 行：captures/experiments/LOG.md")
    return r.result


def console_gone(proc: subprocess.Popen, result: str) -> bool:
    """Ctrl+C 停掉的那一轮之后，控制台多半也收到了 Ctrl+C、停车退出了：等它几秒再看。"""
    if result == "INTERRUPTED":
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    return proc.poll() is not None


def main() -> None:
    a = parse_args()
    out = ROOT / "captures" / "sessions" / time.strftime(f"find_s{a.stage}_%Y%m%d_%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    print(f"stage {a.stage}：{STAGES[a.stage]}　目标 {a.target}　记录在 {out.relative_to(ROOT)}/")
    if not a.mock:
        print("\n".join(preflight()))
    proc, base = start_console(
        out / "console_stdout.txt", "--target", a.target, "--log", mock=a.mock
    )
    try:
        print("等控制台连上小车画面…", flush=True)
        if not wait_for_stream(base):
            raise SystemExit(f"控制台没画面：看 {out.relative_to(ROOT)}/console_stdout.txt")
        print("等检测模型…", flush=True)
        if wait_for_detector(base) != "ready":
            raise SystemExit("检测模型没加载好")
        print(f"控制台 {base}（浏览器打开能看画面和状态）")
        if a.calibrate:  # 会让车动：和每一轮一样，先等人确认
            prompt = "\n>>> 标定转速：车会原地左右小转几下（约半分钟），人站开。回车开始 · s 跳过："
            if a.yes or not input(prompt).strip().lower().startswith("s"):
                calibrate(base)
            else:
                print("  跳过标定，用上次的值（config/patrol.json）")
        k = 0
        while not a.rounds or k < a.rounds:
            k += 1
            if not a.yes:
                ans = (
                    input(f"\n>>> 第 {k} 轮：人偶装膜放好、车放起点，人站开。回车开始 · q 结束：")
                    .strip()
                    .lower()
                )
                if ans.startswith("q"):
                    break
            if console_gone(proc, one_round(a, base, out / f"{k:02d}")):
                print("\n控制台已经停车退出（这一轮记下了）；接着跑就再运行一次这条指令")
                break
    except KeyboardInterrupt:
        print("\n结束")
    finally:
        estop(base)
        stop_console(proc)  # 控制台收尾会再发停车


if __name__ == "__main__":
    main()
