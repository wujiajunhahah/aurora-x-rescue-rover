"""读运行记录（captures/runs/<时间>/）生成报告：每次巡检的结果、各阶段用时、关键事件，并自动标出异常。

    ../.venv/bin/python tools/run_report.py            # 最近一次启动
    ../.venv/bin/python tools/run_report.py --all      # 所有记录，一行一次巡检（看趋势）
    ../.venv/bin/python tools/run_report.py captures/runs/20261126_153000

异常规则写在 ANOMALIES 里：发现新的问题模式就往里加一条，以后每次报告都会自动检查。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "captures" / "runs"


def load(run_dir: Path) -> tuple[dict, list[dict]]:
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf8"))
    events = []
    for line in (run_dir / "events.jsonl").read_text(encoding="utf8").splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue  # 断电时最后一行可能没写完
    return meta, events


def split_runs(events: list[dict]) -> list[list[dict]]:
    """按 run_start / run_end 切成一次次巡检；标定发生在 run_start 之前，归到下一次。"""
    runs, cur = [], []
    for e in events:
        cur.append(e)
        if e["kind"] == "run_end":
            runs.append(cur)
            cur = []
    if any(e["kind"] == "run_start" for e in cur):
        runs.append(cur)  # 没正常结束（断电、强退）
    return runs


def logs(run: list[dict]) -> list[str]:
    return [e["msg"] for e in run if e["kind"] == "log"]


def patrol_events(run: list[dict]) -> list[str]:
    return [m[len("patrol: ") :] for m in logs(run) if m.startswith("patrol: ")]


# ---------------- 异常规则：(名字, 函数(run) -> 说明 或 None) ----------------
def _cmd_failures(run):
    failed = [m for m in logs(run) if m.endswith(" FAILED")]
    if failed:
        kinds = Counter(m.split()[0][:3] for m in failed)
        return f"{len(failed)} commands failed ({dict(kinds)}): WiFi/proxy TUN?"
    return None


def _latency(run):
    lat = [e["latency_ms"] for e in run if e["kind"] == "state" and e.get("latency_ms")]
    if lat and max(lat) > 250:
        return f"command latency up to {max(lat)} ms (median {sorted(lat)[len(lat) // 2]} ms)"
    return None


def _lost(run):
    n = sum("Target lost" in m for m in patrol_events(run))
    return f"target lost {n} time(s) after being found" if n else None


def _not_turning(run):
    n = sum("did not seem to turn" in m or "not turning" in m for m in patrol_events(run))
    return f"car did not turn {n} time(s): wheels lifted / battery / commands" if n else None


def _rate(run):
    for m in patrol_events(run):
        hit = re.search(r"Turn rate x([\d.]+)", m)
        if hit and not 0.7 <= float(hit.group(1)) <= 1.4:
            return f"turn rate x{hit.group(1)} vs calibration: recalibrate (on the floor, no proxy)"
    return None


def _reversed(run):
    hits = [m for m in patrol_events(run) if "was reversed" in m]
    return "; ".join(hits) + " -> rerun calibration" if hits else None


def _calibration(run):
    for e in run:
        if e["kind"] == "calibration" and e.get("state") in ("failed", "partial"):
            return f"calibration {e['state']}: {e.get('error')}"
    return None


def _detect_rate(run):
    scan = [e for e in run if e["kind"] == "state" and e.get("phase") in ("ALIGN", "APPROACH")]
    if len(scan) >= 6:
        rate = sum(e.get("det") is not None for e in scan) / len(scan)
        if rate < 0.6:
            return f"target visible in only {rate:.0%} of samples while aligning/approaching"
    return None


def _video(run):
    ages = [e["frame_age"] for e in run if e["kind"] == "state" and e.get("frame_age")]
    if ages and max(ages) > 1.5:
        return f"video stalled up to {max(ages):.1f} s"
    return None


def _prediction(run):
    """转身刹车时预测的目标方位 vs 随后确认的方位：差太多说明延迟参数不准。"""
    evs, worst = patrol_events(run), 0.0
    for i, m in enumerate(evs):
        hit = re.search(r"predicted ([+-]\d+) deg", m)
        if not hit:
            continue
        conf = next(
            (re.search(r"confirmed at ([+-]\d+)", n) for n in evs[i + 1 :] if "confirmed at" in n),
            None,
        )
        if conf:
            worst = max(worst, abs(int(conf.group(1)) - int(hit.group(1))))
    if worst > 15:
        return f"mid-turn prediction off by {worst} deg: tune frame_latency_s / stop_latency_s"
    return None


def _compass(run):
    evs = patrol_events(run)
    miss = sum("no overlap match" in m for m in evs)
    fixes = sum(m.startswith("Compass: turned") or "spun a full circle" in m for m in evs)
    if miss and miss >= fixes:
        return f"compass matched {fixes} sector(s), missed {miss}: low texture? face furniture"
    return None


def _spun(run):
    if any("spun a full circle" in m for m in patrol_events(run)):
        return "car spun a full circle on a planned turn: turn rate was far off, recalibrate"
    return None


ANOMALIES = [
    ("commands", _cmd_failures),
    ("latency", _latency),
    ("video", _video),
    ("calibration", _calibration),
    ("not turning", _not_turning),
    ("turn rate", _rate),
    ("direction", _reversed),
    ("lost target", _lost),
    ("prediction", _prediction),
    ("compass", _compass),
    ("spun", _spun),
    ("detection", _detect_rate),
]


def phase_times(run: list[dict]) -> dict[str, float]:
    states = [e for e in run if e["kind"] == "state"]
    out: Counter = Counter()
    for a, b in zip(states, states[1:]):
        if b["t"] - a["t"] > 2.0:
            continue  # 中间没有快照（标定结束到巡检开始、断网）：不算进任何阶段
        key = "CALIBRATE" if a.get("calibrating") else a.get("phase", "?")
        out[key] += b["t"] - a["t"]
    return {k: round(v, 1) for k, v in out.most_common()}


def summarize(run: list[dict]) -> dict:
    end = next((e for e in run if e["kind"] == "run_end"), None)
    return {
        "result": end["result"] if end else "UNFINISHED",
        "elapsed_s": end["elapsed_s"] if end else None,
        "message": end["message"] if end else "",
        "phases": phase_times(run),
        "events": patrol_events(run),
        "anomalies": [f"{name}: {msg}" for name, fn in ANOMALIES if (msg := fn(run))],
    }


def report(run_dir: Path) -> None:
    meta, events = load(run_dir)
    print(
        f"# {run_dir.name}  target={meta.get('target')}  version={meta.get('version')}"
        f"  src={meta.get('src_hash', '?')}"
    )
    for e in events:
        if e["kind"] == "calibration":
            print(f"calibration: {e.get('state')} {e.get('result')} {e.get('error') or ''}")
    runs = split_runs(events)
    if not runs:
        print("no patrol runs recorded")
    for i, run in enumerate(runs, 1):
        s = summarize(run)
        print(f"\n## run {i}: {s['result']} after {s['elapsed_s']} s  {s['message']}")
        print("phases (s): " + ", ".join(f"{k} {v}" for k, v in s["phases"].items()))
        for ev in s["events"]:
            print(f"  {ev}")
        for a in s["anomalies"] or ["none"]:
            print(f"  !! {a}" if a != "none" else "  anomalies: none")


def overview() -> None:
    for d in sorted(p for p in RUNS.iterdir() if (p / "events.jsonl").exists()):
        _, events = load(d)
        for i, run in enumerate(split_runs(events), 1):
            s = summarize(run)
            flags = ", ".join(a.split(":")[0] for a in s["anomalies"]) or "-"
            print(f"{d.name} #{i}: {s['result']:10} {s['elapsed_s'] or '':>6}s  anomalies: {flags}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir", nargs="?", type=Path)
    ap.add_argument("--all", action="store_true", help="所有记录的一行摘要")
    args = ap.parse_args()
    if not RUNS.exists() and not args.run_dir:
        sys.exit("还没有运行记录：真车启动控制台会自动写到 captures/runs/")
    if args.all:
        overview()
        return
    run_dir = args.run_dir or max(p for p in RUNS.iterdir() if (p / "events.jsonl").exists())
    report(run_dir)


if __name__ == "__main__":
    main()
