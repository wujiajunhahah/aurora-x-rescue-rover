"""演示动画的数据：用模拟器把 find.py 三个阶段各真跑一轮，逐帧轨迹压成 docs/viewer/data/*.json。

    "/Users/wujiajun/Downloads/TLE- PD/.venv/bin/python" "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car/tools/export_demo.py"
    ... export_demo.py s2        # 只重录一个场景

跑的是真实代码（find.py → roam → 控制台 → 巡检），只有车和摄像头是模拟器（src/search_car/mock.py）。
演示页 docs/viewer/demo.html 播放这些数据，所以算法改了重新导出一次，动画就跟着变，不用改页面。
每个场景按真车速度实时跑，约 1~3 分钟，一个接一个跑（同时起几个控制台会抢到同一个端口）。
"""

# ruff: noqa: E501  命令行示例和中文说明不拆行
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from search_car.settings import load_patrol_config  # noqa: E402
from search_car.targets import DEMO_TARGET  # noqa: E402

OUT = ROOT / "docs" / "viewer" / "data"
# 场景：模拟器坐标（米），车从 (0, 0) 出发、车头朝 -z；x 向右。RANGE = 装膜后认得出的距离
SCENARIOS = {
    "s1": {
        "stage": 1,
        "title": "1 原地找",
        "note": "人偶在左后方 1 m：原地扫（舵机 4 个视点 + 车身每次 90°）→ 对准 → 靠近 → 停。贴近时冒小框的概率调到 30%，让 D-042 那一幕出现",
        "env": {"TARGET": "-0.8,0.6", "RANGE_M": "1.3", "PARTIAL": "0.3"},
        "seconds": 150,
    },
    "s2": {
        "stage": 2,
        "title": "2 走着找",
        "note": "人偶在 1 m 外认不出的地方：每个地方扫满一整圈 → 没有就沿扩展方形走下一段（边走边扫，两个不同的帧都看到才停）",
        "env": {"TARGET": "-1.1,0.4", "RANGE_M": "1.0"},
        "seconds": 240,
    },
    "s3": {
        "stage": 3,
        "title": "3 避障找",
        "note": "固件避障巡航一直走（前方 20 cm 内有东西就转开），摄像头同时左右扫、一直识别，认出就停下对准靠近；场地里放了两个纸箱（D-052）",
        "env": {
            "TARGET": "1.0,-1.25",
            "RANGE_M": "1.0",
            "OBSTACLES": "0.05,-0.45,0.12;0.45,-0.8,0.1",
        },
        "seconds": 240,
    },
}
STATUS = re.compile(r"^\s*([\d.]+)s\s{3}([A-Z_]+): (.*)$")  # roam 的状态行（巡检阶段 + 提示）
EVENT = re.compile(r"^\s*([\d.]+)s (.*)$")


def start(key: str, trace: Path) -> tuple[subprocess.Popen, float]:
    sc = SCENARIOS[key]
    # 模拟车按模拟控制台以为的转速转（模拟器不读真车标定，find.py --mock 也一样），转角才对得上
    rate = load_patrol_config(DEMO_TARGET, None).rotate_deg_per_s
    env = {
        **os.environ,
        "SEARCH_CAR_MOCK_TRACE": str(trace),
        "SEARCH_CAR_MOCK_ROTATE_DPS": str(rate),
    }
    env.update({f"SEARCH_CAR_MOCK_{k}": v for k, v in sc["env"].items()})
    cmd = [sys.executable, str(ROOT / "tools" / "find.py"), "--mock", "--yes", "--rounds", "1"]
    cmd += ["--stage", str(sc["stage"]), "--seconds", str(sc["seconds"])]
    # macOS：跑的时候别睡。12-02 导出到一半睡着，轨迹里空了几段几百秒，那份作废
    if shutil.which("caffeinate"):
        cmd = ["caffeinate", "-i", *cmd]
    return subprocess.Popen(
        cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    ), time.time()


def round_events(stage: int, since: float) -> list[tuple[float, str]]:
    """这一轮 find.py 自己说的话（不含状态行）：captures/sessions/find_s<阶段>_<时间>/01/events.txt。"""
    dirs = [
        d
        for d in (ROOT / "captures" / "sessions").glob(f"find_s{stage}_*")
        if d.stat().st_mtime >= since
    ]
    if not dirs:
        return []
    f = max(dirs, key=lambda d: d.stat().st_mtime) / "01" / "events.txt"
    out = []
    for line in f.read_text().splitlines() if f.exists() else []:
        m = EVENT.match(line)
        if m and not STATUS.match(line):
            out.append((float(m.group(1)), m.group(2).strip()))
    return out


def convert(key: str, trace: Path, since: float) -> dict:
    rows = [json.loads(x) for x in trace.read_text().splitlines() if x.strip()]
    world, rows = rows[0]["world"], rows[1:]
    rec = next((r for r in rows if r.get("rec")), None)  # find.py 一开始就录像：以它为这一轮的 0 秒
    if rec is None:
        raise SystemExit(f"{key}：轨迹里没有录像开始，find.py 可能没跑起来")
    t0, rows = rec["t"], [r for r in rows if r["t"] >= rec["t"]]
    phases, msgs, frames, dets, events = [], [], [], [], []

    def idx(lst: list, v: str) -> int:
        if v not in lst:
            lst.append(v)
        return lst.index(v)

    for r in rows:
        t = round(r["t"] - t0, 2)
        frames.append(
            [
                t,
                r["x"],
                r["z"],
                r["yaw"],
                r["pan"],
                int(r["moving"]),
                idx(phases, r["phase"]),
                idx(msgs, r["msg"]),
            ]
        )
        dets += [[t, *d] for d in r.get("dets", [])]
        events += [[t, e.split("s ", 1)[-1].strip(), "patrol"] for e in r.get("events", [])]
    events += [
        [round(t, 2), msg, "find"] for t, msg in round_events(SCENARIOS[key]["stage"], since)
    ]
    events.sort(key=lambda e: e[0])
    end = next((e for e in reversed(events) if e[1].startswith("done:")), None)
    return {
        "key": key,
        **{k: SCENARIOS[key][k] for k in ("stage", "title", "note")},
        "generated": time.strftime("%Y-%m-%d %H:%M"),
        "code": subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True
        ).stdout.strip(),
        "world": world,
        "result": end[1].removeprefix("done: ") if end else "",
        "bumps": rows[-1]["bumps"] if rows else 0,
        "phases": phases,
        "msgs": msgs,
        "frames": frames,
        "dets": dets,
        "events": events,
    }


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "keys", nargs="*", default=list(SCENARIOS), help="场景（默认全部）：" + " ".join(SCENARIOS)
    )
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="demo_trace_"))
    for key in a.keys:
        trace = tmp / f"{key}.jsonl"
        proc, since = start(key, trace)
        out, _ = proc.communicate(timeout=SCENARIOS[key]["seconds"] + 180)
        if proc.returncode:
            raise SystemExit(f"{key}：find.py 退出码 {proc.returncode}\n{out[-2000:]}")
        data = convert(key, trace, since)
        path = OUT / f"find_{key}.json"
        path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
        dur = data["frames"][-1][0] if data["frames"] else 0
        print(
            f"{key} {data['title']}：{data['result'] or '没跑完'} · {dur:.0f} s · 碰撞 {data['bumps']} · {path.stat().st_size // 1024} KB → {path.relative_to(ROOT)}"
        )


if __name__ == "__main__":
    main()
