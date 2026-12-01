"""真车一键找目标（瓶子、人偶…）：离线运行，启动控制台后直接搜索，结果打包到 captures/sessions/。

    cd "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car"
    ../.venv/bin/python tools/real_car_session.py               # 直接找瓶子（用已保存的真车参数）
    ../.venv/bin/python tools/real_car_session.py --target mannequin-cv   # 找人偶（装膜 + 增强）
    ../.venv/bin/python tools/real_car_session.py --trials 3    # 连找 3 次，每次换个摆放角度
    ../.venv/bin/python tools/real_car_session.py --calibrate   # 先重新标定（换了电池/地面时）

流程：检查网络 → 启动控制台（自己选 8090 以上的空闲端口）→ 按回车 → 搜索、对准、靠近、停车
（最多 180 s）→ 打包运行记录和报告。参数用 config/patrol.json 里上次真车标定的值，不再自动标定；
找到目标后的第一次转动会自检转向，对准时每一步都按画面实测修正转速。
任何时候 Ctrl+C = 急停并保存已有结果。
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
import urllib.error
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

PY = sys.executable


def say(msg: str) -> None:
    print(f"\n=== {msg}", flush=True)


ASK = True
PLACEMENTS = (
    "车前方 0.5~1 m 任意方向",
    "车左前方约 45°、0.8 m",
    "车右侧约 90°、0.8 m（扫描时舵机转到边上才看得到）",
    "车正前方约 1.2 m",
)


def confirm(msg: str) -> None:
    if not ASK:
        print(f"\n>>> {msg}")
        return
    input(f"\n>>> {msg}\n    准备好了按回车（Ctrl+C 取消）")


def run_patrol(base: str, seconds: float, until_done: bool) -> dict:
    try:  # 标定单独做（--calibrate）
        r = api(base, "/api/patrol", {"action": "start", "calibrate": False})
    except urllib.error.HTTPError as exc:  # 409：急停中、网络走代理、检测器没好
        raise SystemExit(f"控制台拒绝开始：{json.loads(exc.read()).get('error')}") from None
    if not r.get("ok"):
        raise SystemExit(f"控制台拒绝开始：{r}")
    t0, last = time.time(), ""
    while time.time() - t0 < seconds:
        time.sleep(1.0)
        st = api(base, "/api/status")
        p, c = st["patrol"], st["calibration"]
        msg = (
            f"calibrating {c['step']}"
            if c["state"] == "running"
            else f"{p['phase']}: {p['message']}"
        )
        if msg != last:
            print(f"  [{time.time() - t0:5.1f}s] {msg}", flush=True)
            last = msg
        if until_done and p["phase"] in ("ARRIVED", "LOCKED", "NOT_FOUND", "ABORTED"):
            break
        if c["state"] in ("failed", "never") and c.get("blocked"):
            print("  calibration says the car did not move: check wheels / battery")
            break
    api(base, "/api/patrol", {"action": "stop"})
    return api(base, "/api/status")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", default="bottle", help="找什么（config/targets.json 里的名字）")
    ap.add_argument("--trials", type=int, default=1, help="找几次（每次换个摆放角度）")
    ap.add_argument("--calibrate", action="store_true", help="先重新标定（换了电池或地面时）")
    ap.add_argument("--profile", action="store_true", help="先测转动/前进曲线（排查用）")
    ap.add_argument("--mock", action="store_true", help="用模拟器演练整套流程")
    ap.add_argument("--yes", action="store_true", help="不等回车（演练用）")
    args = ap.parse_args()
    global ASK
    ASK = not args.yes

    out = ROOT / "captures" / "sessions" / time.strftime("session_%Y%m%d_%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    summary: dict = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "steps": {}}
    proc = None
    base = ""
    try:
        say("0. 检查网络、启动控制台")
        summary["preflight"] = ["mock"] if args.mock else preflight()
        extra = ["--log"] if args.mock else []  # 演练：模拟器也写运行记录
        proc, base = start_console(
            out / "console_stdout.txt", "--target", args.target, *extra, mock=args.mock
        )
        port = int(base.rsplit(":", 1)[1])
        if not wait_for_stream(base):
            raise SystemExit("控制台起来了但没有画面：看 console_stdout.txt")
        print("  等检测模型加载（第一次可能要一分钟）…", flush=True)
        if wait_for_detector(base) != "ready":
            raise SystemExit("检测模型没加载好：看 console_stdout.txt")
        st = api(base, "/api/status")
        summary["console"] = {
            "port": port,
            "run_dir": st.get("run_dir"),
            "video_fps": st["stream"]["fps"],
            "link": st["link"],
            "config_ok": st.get("config_ok"),
            "detector": st["detector"].get("state"),
            "patrol_config": st["patrol_config"],
        }
        fps, lat = st["stream"]["fps"], st["link"].get("latency_ms")
        print(f"  console on {base}, video {fps} fps, link {lat} ms")
        print(f"  网页也能看：浏览器打开 {base}")

        if args.profile:
            confirm("转动/前进曲线：车放在地上，四周留 50 cm，摄像头对着有家具、门框的方向")
            r = subprocess.run(
                [PY, str(ROOT / "tools" / "motion_profile.py"), "--base", base],
                cwd=ROOT,
                text=True,
                capture_output=True,
            )
            print(r.stdout[-3000:], r.stderr[-1500:])
            (out / "motion_profile.txt").write_text(r.stdout + r.stderr)
            summary["steps"]["motion_profile"] = (
                "ok" if r.returncode == 0 else f"exit {r.returncode}"
            )

        if args.calibrate:
            confirm("标定：车会原地左右小转几下（不前进）")
            api(base, "/api/calibrate", {})
            time.sleep(1)
            wait_until(lambda: api(base, "/api/status")["calibration"]["state"] != "running", 90)
            cal = api(base, "/api/status")["calibration"]
            print(f"  calibration: {cal['state']} {cal['result']} {cal['error']}")
            summary["steps"]["calibration"] = cal

        trials = summary["steps"]["search"] = []
        for k, where in enumerate(PLACEMENTS[: args.trials], 1):
            confirm(f"找 {args.target} {k}/{args.trials}：目标放在{where}，车四周留 50 cm")
            # 每次搜索都自动录像（captures/recordings/，视频不入库）；Ctrl+C 也会停录
            video = api(base, "/api/record", {"on": True}).get("file")
            print(f"  recording {video}")
            try:
                st = run_patrol(base, 180, until_done=True)
            except KeyboardInterrupt:
                if not args.mock:  # 演练不记进实验总表
                    explog.record(
                        "real_car_session", args.target, "INTERRUPTED", None, out, video=video
                    )
                raise
            finally:
                try:
                    api(base, "/api/record", {"on": False})
                except OSError:
                    pass
            p = st["patrol"]
            row = {"placement": where, "result": p["result"], "message": p["message"]}
            row["video"] = video
            row["elapsed"] = p["elapsed"]
            print(f"  result: {p['result']} after {p['elapsed']} s — {p['message']}")
            if ASK:
                row["note"] = input("    看到什么问题随手记一句（回车跳过）：").strip()
            trials.append(row)
            if not args.mock:  # 演练不记进实验总表
                n = explog.record(
                    "real_car_session",
                    args.target,
                    p["result"],
                    p["elapsed"],
                    out,
                    video=video,
                    note=row.get("note", ""),
                    message=p["message"],
                )
                print(f"  实验总表第 {n} 行：captures/experiments/LOG.md")
    except KeyboardInterrupt:
        print("\n  Ctrl+C：急停")
        summary["interrupted"] = True
        if base:
            try:
                api(base, "/api/estop", {})
            except OSError:
                pass
    except SystemExit as exc:
        summary["error"] = str(exc)
        print(f"\n  stopped: {exc}")
    finally:
        if proc is not None:
            if base:
                try:
                    run_dir = api(base, "/api/status").get("run_dir")
                    summary.setdefault("console", {})["run_dir"] = run_dir
                except OSError:
                    pass
            stop_console(proc)  # 等同 Ctrl+C：控制台正常收尾，先发停车再退出
        bundle(out, summary)


def bundle(out: Path, summary: dict) -> None:
    say("5. 打包结果")
    run_dir = (summary.get("console") or {}).get("run_dir")
    if run_dir and (ROOT / run_dir).exists():
        shutil.copytree(ROOT / run_dir, out / "run", dirs_exist_ok=True)
        rep = subprocess.run(
            [PY, str(ROOT / "tools" / "run_report.py"), str(ROOT / run_dir)],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        (out / "report.txt").write_text(rep.stdout + rep.stderr)
        print(rep.stdout[-3000:])
    motion = sorted((ROOT / "captures" / "motion").glob("motion_*.json"))
    if motion and motion[-1].stat().st_mtime > time.time() - 3600:
        shutil.copy(motion[-1], out / motion[-1].name)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, default=str)
    )
    print(f"\n全部结果在：{out.relative_to(ROOT)}/")
    print("回到有网的地方，告诉 Claude「测完了」就行，它会直接读这个文件夹。")


if __name__ == "__main__":
    main()
