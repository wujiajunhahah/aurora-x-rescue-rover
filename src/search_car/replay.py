"""复盘一轮：把录像和控制台运行记录按时间对齐，看真实画面里到底发生了什么（不连车、不用网）。

    录像        captures/recordings/rec_<时间>.avi（+ 同名 .times：每帧时间，12-01 起才有）
    运行记录    captures/runs/<时间>/events.jsonl（每 0.5 s 一次状态快照、每条指令、巡检说的话）
    找人偶事件  实验总表那一行「文件夹」里的 events.txt（走一段、转弯、走的途中看到……）

load() 读进来并按时间对齐；write() 出 summary.md、keys.jpg、strip.jpg、timeline.png、frames.csv。
离线检测可选：用同一个检测器把每一帧重跑一遍，回答「当时画面里到底认不认得出人偶」。
只读记录，不改任何东西；命令行入口是 tools/replay.py。
"""

from __future__ import annotations

import bisect
import csv
import json
import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from .console_client import ROOT

RECORDINGS = ROOT / "captures" / "recordings"
RUNS = ROOT / "captures" / "runs"
OUT = ROOT / "captures" / "replays"
EXPLOG = ROOT / "captures" / "experiments" / "log.jsonl"

MOTIONS = {1: "forward", 2: "back", 3: "left", 4: "right", 5: "rot_left", 6: "rot_right"}
ZH = {
    "forward": "前进", "back": "后退", "left": "左移", "right": "右移",
    "rot_left": "左转", "rot_right": "右转",
}  # fmt: skip
# 巡检 / 找人偶说的话里，这些值得在拼图里单独看一眼（小写比较）
KEY_WORDS = (
    "confirmed", "facing", "out of view", "lost", "arrived", "almost", "drifted", "spotted",
    "not turn", "not reach", "scanned all", "no target", "fills", "too close", "no fresh",
    "seen while moving", "drive straight", "cruise", "turned", "avoid", "error", "ignored",
)  # fmt: skip
PHASE_COLORS = {
    "SCAN": "#4c78a8", "TURN": "#9ecae9", "CONFIRM": "#eeca3b", "PROBE": "#d6a5c9",
    "ALIGN": "#f58518", "APPROACH": "#54a24b", "ARRIVED": "#e45756",
}  # fmt: skip


@dataclass
class Cmd:
    t: float
    text: str  # 例如 $6,563,0,0#
    ok: bool
    motion: str | None = None  # forward / rot_left …；停车、舵机、灯、配置为 None
    ms: int = 0


@dataclass
class Replay:
    video: Path
    times: list[float]  # 每帧的时间（epoch 秒）
    exact: bool  # True = 来自 .times；False = 按文件名（起）和修改时间（止）均匀估，误差约 ±1 s
    row: dict | None = None  # 实验总表那一行（有的话）
    run_dir: Path | None = None
    meta: dict = field(default_factory=dict)
    states: list[dict] = field(default_factory=list)
    cmds: list[Cmd] = field(default_factory=list)
    notes: list[tuple[float, str]] = field(default_factory=list)  # (时间, 巡检 / 找人偶说的话)
    starts: list[float] = field(default_factory=list)  # 每次巡检开始（找人偶每个地方一次）
    ends: list[dict] = field(default_factory=list)
    dets: list[dict | None] = field(default_factory=list)  # 离线重跑：每帧最好的一个框
    shift: float = 0.0  # 老录像按检测框对齐时，帧时间整体挪了多少秒
    _st: list[float] = field(default_factory=list, repr=False)

    @property
    def t0(self) -> float:
        return self.times[0] if self.times else 0.0

    @property
    def mock(self) -> bool:
        return bool(self.meta.get("mock"))

    @property
    def target(self) -> str:
        return self.meta.get("target") or (self.row or {}).get("目标") or "mannequin-cv"

    def cfg(self, key: str, default=None):
        """当时用的巡检参数（运行记录 meta.json 里存的那份）。"""
        return (self.meta.get("patrol_config") or {}).get(key, default)

    def state_at(self, t: float, within: float = 0.75) -> dict | None:
        """t 时刻控制台的状态 = 之前最近的一次快照（每 0.5 s 一次；巡检没在跑时没有）。"""
        i = bisect.bisect_right(self._st, t) - 1
        if i < 0 or t - self._st[i] > within:
            return None
        return self.states[i]

    def live_det(self, t: float, fresh: float = 1.0) -> dict | None:
        """t 时刻控制台刚检到的框。快照里的 det 是「上一次检到的」，超过 fresh 秒没更新就不算。"""
        st = self.state_at(t)
        if not st or not st.get("det") or t - st.get("det_since", st["t"]) > fresh:
            return None
        return st["det"]

    def frame_at(self, t: float) -> int:
        return min(max(bisect.bisect_left(self.times, t), 0), len(self.times) - 1)


# ---------------- 读记录 ----------------
def _epoch(stamp: str) -> float:
    return time.mktime(time.strptime(stamp, "%Y%m%d_%H%M%S"))


def frame_times(video: Path, n: int) -> tuple[list[float], bool]:
    """每帧的时间。有 .times 就用它（精确）；没有就在文件名时间和修改时间之间均匀摊（老录像）。"""
    side = video.with_suffix(".times")
    if side.exists():
        ts = [float(x) for x in side.read_text().split()]
        if len(ts) >= n > 0:
            return ts[:n], True
    start = _epoch(video.stem[4:])
    step = max(video.stat().st_mtime - start, 0.1) / max(n, 1)
    return [start + (i + 0.5) * step for i in range(n)], False


def parse_cmd(t: float, msg: str) -> Cmd:
    """控制台日志里的一条指令，例如 `$6,563,0,0# ok`、`$U15# FAILED …`。"""
    text, _, status = msg.partition(" ")
    m = re.match(r"\$([1-7]),(\d+),", text)
    motion = MOTIONS.get(int(m[1])) if m else None
    return Cmd(t, text, status.startswith("ok"), motion, int(m[2]) if motion else 0)


def _t_of(line: str) -> float:
    m = re.match(r'\{"t": ([0-9.]+)', line)
    return float(m[1]) if m else 0.0


def find_run_dir(t0: float, t1: float, runs: Path = RUNS) -> Path | None:
    """录像那段时间在跑的控制台 = 那段时间里事件最多的运行记录（同时开着两个控制台也分得清）。"""
    best, most = None, 0
    for ev in runs.glob("*/events.jsonl"):
        try:
            started = _epoch(ev.parent.name)
        except ValueError:
            continue
        if not t0 - 12 * 3600 <= started <= t1:
            continue
        with ev.open() as f:
            n = sum(1 for ln in f if t0 <= _t_of(ln) <= t1)
        if n > most:
            best, most = ev.parent, n
    return best


def read_run(rp: Replay, folder: Path) -> None:
    """读运行记录里录像那段时间（前后各放宽 1 s）的状态、指令、巡检说的话。"""
    rp.run_dir = folder
    meta = folder / "meta.json"
    rp.meta = json.loads(meta.read_text()) if meta.exists() else {}
    lo, hi = rp.t0 - 1, (rp.times[-1] if rp.times else rp.t0) + 1
    with (folder / "events.jsonl").open() as f:
        for ln in f:
            try:
                e = json.loads(ln)
            except ValueError:
                continue
            t, kind = e.get("t", 0.0), e.get("kind")
            if not lo <= t <= hi:
                continue
            if kind == "state":
                rp.states.append(e)
            elif kind == "run_start":
                rp.starts.append(t)
            elif kind == "run_end":
                rp.ends.append(e)
            elif kind == "log":
                msg = str(e.get("msg", ""))
                if msg.startswith("$"):
                    rp.cmds.append(parse_cmd(t, msg))
                else:
                    rp.notes.append((t, msg.removeprefix("patrol: ")))
    rp.states.sort(key=lambda s: s["t"])
    rp._st = [s["t"] for s in rp.states]
    prev, since = None, 0.0
    for s in rp.states:  # 快照里的 det 是巡检「上一次检到的」：记下它是什么时候出现的
        if s.get("det") != prev:
            prev, since = s.get("det"), s["t"]
        s["det_since"] = since


def read_round(rp: Replay, folder: Path) -> None:
    """找人偶那一轮的 events.txt（行首是距开始的秒数，和录像起点差不到 0.2 s）。"""
    ev = folder / "events.txt"
    if not ev.exists():
        return
    for ln in ev.read_text().splitlines():
        m = re.match(r"\s*(\d+(?:\.\d+)?)s\s+(.*)", ln)
        if m:
            rp.notes.append((rp.t0 + float(m[1]), "roam: " + m[2].strip()))


def log_rows(path: Path = EXPLOG) -> list[dict]:
    """实验总表的每一行（log.jsonl）。"""
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


def load(video: Path, row: dict | None = None, runs: Path = RUNS) -> Replay:
    """读一段录像和它对应的记录。row 不给就按录像文件名去实验总表里找。"""
    import cv2

    cap = cv2.VideoCapture(str(video))
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.release()
    times, exact = frame_times(video, n)
    if row is None:
        row = next((r for r in log_rows() if r.get("视频") == video.name), None)
    rp = Replay(video, times, exact, row=row)
    if times and (d := find_run_dir(times[0] - 1, times[-1] + 1, runs)):
        read_run(rp, d)
    if row and row.get("文件夹"):
        read_round(rp, ROOT / row["文件夹"])
    rp.notes.sort()
    return rp


def latest_real_video(recordings: Path = RECORDINGS, runs: Path = RUNS) -> Path | None:
    """最新一段真车录像（模拟器录的跳过：看对应运行记录 meta.json 里的 mock）。"""
    for v in sorted(recordings.glob("rec_*.avi"), reverse=True):
        try:
            t0 = _epoch(v.stem[4:])
        except ValueError:
            continue
        d = find_run_dir(t0, v.stat().st_mtime, runs)
        meta = d / "meta.json" if d else None
        if not (meta and meta.exists() and json.loads(meta.read_text()).get("mock")):
            return v
    return None


# ---------------- 分析 ----------------
def fit_shift(rp: Replay, lo: float, hi: float, step: float = 0.05) -> float:
    """拿控制台当时新检到的框和离线重跑的框比位置、高度，找最吻合的整体偏移（秒，lo~hi）。

    画面时间 + shift = 控制台的时间。偏差有两部分：老录像的帧时间是按文件时间估的（文件名只到秒），
    以及状态快照每 0.5 s 才记一次、比画面晚。至少 60% 的框配得上才算数；配不上就不挪（0）。
    """
    live = [(s["t"], s["det"]) for s in rp.states if s.get("det") and s.get("det_since") == s["t"]]
    if len(live) < 3 or not rp.dets:
        return 0.0
    need, best, best_err = max(3, math.ceil(0.6 * len(live))), 0.0, float("inf")
    for k in sorted(range(round(lo / step), round(hi / step) + 1), key=abs):  # 一样好取挪得少的
        errs = []
        for t, ld in live:
            i = rp.frame_at(t - k * step)
            if i < len(rp.dets) and (od := rp.dets[i]):
                errs.append(abs(od["cx"] - ld["cx"]) + abs(od["h"] - ld["h"]))
        if len(errs) >= need and sum(errs) / len(errs) < best_err - 1e-9:
            best, best_err = k * step, sum(errs) / len(errs)
    return round(best, 2)


def key_moments(rp: Replay, limit: int = 20) -> list[tuple[float, str]]:
    """值得看的时刻：阶段变了、第一次检到、巡检说了关键的话、第一次指令发不出去、最后一帧。"""
    keys, last = [], None
    for s in rp.states:
        if s.get("phase") != last:
            keys.append((s["t"], f"-> {s.get('phase')}"))
            last = s.get("phase")
    first = next((s for s in rp.states if s.get("det")), None)
    if first:
        keys.append((first["t"], f"first detection (conf {first['det']['conf']:.2f})"))
    keys += [(t, m) for t, m in rp.notes if any(w in m.lower() for w in KEY_WORDS)]
    keys += [(c.t, f"{c.text} FAILED") for c in rp.cmds if not c.ok][:1]
    if not rp.times:
        return []
    keys.append((rp.times[-1], "last frame"))
    keys = sorted(k for k in keys if rp.times[0] - 0.5 <= k[0] <= rp.times[-1] + 0.5)
    if len(keys) > limit:  # 太多：均匀挑，第一个和最后一个都留着
        step = (len(keys) - 1) / (limit - 1)
        keys = [keys[round(i * step)] for i in range(limit)]
    return keys


def coverage(states: list[dict], center: int, sign: int, hfov: float, step: int = 5) -> list[bool]:
    """扫描时看过的方向，step 度一格。

    方向 = 车头朝向 + 舵机方位（0 = 这次巡检开始时的车头，右转为正）。
    """
    bins = [False] * (360 // step)
    for s in states:
        if s.get("phase") != "SCAN" or s.get("servo") is None:
            continue
        look = (s.get("heading") or 0.0) + sign * (s["servo"] - center)
        for k in range(len(bins)):
            if abs(((k + 0.5) * step - look + 180) % 360 - 180) <= hfov / 2:
                bins[k] = True
    return bins


def gaps(bins: list[bool], step: int = 5) -> list[tuple[int, int]]:
    """没看过的方向连成段 [(起, 止)]，度；跨 0° 的缺口算一段（例如 (330, 20)）。"""
    if all(bins):
        return []
    if not any(bins):
        return [(0, 360)]
    n, start, out, run = len(bins), bins.index(True), [], None
    for j in range(1, n + 1):
        k = (start + j) % n
        if not bins[k] and run is None:
            run = k
        elif bins[k] and run is not None:
            out.append((run * step, k * step))
            run = None
    return out


def station_coverage(rp: Replay, step: int = 5) -> list[tuple[int, list[tuple[int, int]]]]:
    """每次巡检（找人偶每个地方一次）扫过多少度、哪些方向没看过。按巡检自己估的车头朝向算。"""
    if not rp.states:
        return []
    cuts = sorted({rp.states[0]["t"], *rp.starts})
    center, sign, hfov = rp.cfg("servo_center", 90), rp.cfg("pan_sign", 1), rp.cfg("hfov_deg", 60)
    out = []
    for a, b in zip(cuts, [*cuts[1:], float("inf")]):
        seg = [s for s in rp.states if a <= s["t"] < b]
        if any(s.get("phase") == "SCAN" for s in seg):
            bins = coverage(seg, center, sign, hfov, step)
            out.append((sum(bins) * step, gaps(bins, step)))
    return out


def numbers(rp: Replay) -> list[tuple[str, str]]:
    """关键数字（summary.md 和终端用）。"""
    at = lambda t: f"{t - rp.t0:.1f} s"  # noqa: E731
    out = [
        ("巡检结果", f"{e.get('result')}（{e.get('elapsed_s')} s）{e.get('message') or ''}")
        for e in rp.ends
    ]
    first = next((s for s in rp.states if s.get("det")), None)
    out.append(
        (
            "当时第一次检到",
            f"{at(first['t'])}（conf {first['det']['conf']:.2f}，{first.get('phase')}）"
            if first
            else "没检到",
        )
    )
    if rp.dets:
        thr = rp.cfg("min_conf", 0.45)
        hits = [i for i, d in enumerate(rp.dets) if d and d["conf"] >= thr]
        first_hit = at(rp.times[hits[0]]) if hits else "整段都认不出"
        out.append((f"离线重跑第一次认得出（conf ≥ {thr}）", first_hit))
        out.append(("离线重跑认得出的帧", f"{len(hits)} / {len(rp.dets)}"))
    for ph in ("CONFIRM", "ALIGN", "APPROACH", "ARRIVED"):
        s = next((s for s in rp.states if s.get("phase") == ph), None)
        if s:
            out.append((f"第一次进入 {ph}", at(s["t"])))
    lost = [t for t, m in rp.notes if "lost" in m.lower()]
    when = f"（{'、'.join(at(t) for t in lost[:8])}）" if lost else ""
    out.append(("跟丢", f"{len(lost)} 次{when}"))
    moves: dict[str, tuple[int, int]] = {}
    for c in rp.cmds:
        if c.motion:
            n, ms = moves.get(c.motion, (0, 0))
            moves[c.motion] = (n + 1, ms + c.ms)
    out += [(ZH[k], f"{n} 次，共 {ms / 1000:.1f} s") for k, (n, ms) in moves.items()]
    bad = [c for c in rp.cmds if not c.ok]
    first_bad = f"（第一次 {at(bad[0].t)}：{bad[0].text}）" if bad else ""
    out.append(("指令发不出去", f"{len(bad)} 次{first_bad}"))
    if rp.dets:
        last = next((d for d in reversed(rp.dets) if d), None)
        h = f"{last['h']:.2f} 画面高" if last else "没看到"
        out.append(("最后一次看到人偶时的框高（离线）", h))
    for k, (deg, miss) in enumerate(station_coverage(rp), 1):
        holes = "、".join(f"{a}°~{b}°" for a, b in miss) or "无"
        out.append((f"第 {k} 次巡检扫过的方向", f"{deg}° / 360°，没看过：{holes}"))
    return out


# ---------------- 出图 ----------------
def _label(img, text: str, org: tuple[int, int], scale: float) -> None:
    import cv2

    text = text.encode("ascii", "replace").decode()  # OpenCV 只会画英文
    (w, h), base = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, 1)
    x, y = org
    cv2.rectangle(img, (x - 1, y - h - 2), (x + w + 1, y + base), (0, 0, 0), -1)
    cv2.putText(img, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale, (255, 255, 255), 1, cv2.LINE_AA)


def _box(img, d: dict, color: tuple[int, int, int], thick: int) -> None:
    import cv2

    hh, ww = img.shape[:2]
    p0 = (int((d["cx"] - d["w"] / 2) * ww), int((d["cy"] - d["h"] / 2) * hh))
    p1 = (int((d["cx"] + d["w"] / 2) * ww), int((d["cy"] + d["h"] / 2) * hh))
    cv2.rectangle(img, p0, p1, color, thick)


def _tile(rp: Replay, frame, i: int, label: str, size: tuple[int, int] = (320, 240)):
    """一帧缩略图：左上 = 时间、阶段、舵机；下面一句话。

    绿框 = 当时控制台看到的，黄框 = 离线重跑看到的。
    """
    import cv2

    img = cv2.resize(frame, size) if frame.shape[1::-1] != size else frame.copy()
    scale = 0.38 * size[0] / 320
    st = rp.state_at(rp.times[i])
    if i < len(rp.dets) and rp.dets[i]:
        _box(img, rp.dets[i], (0, 210, 255), 1)
    if live := rp.live_det(rp.times[i]):
        _box(img, live, (0, 230, 0), 2)
    head = f"{rp.times[i] - rp.t0:5.1f}s"
    if st:
        head += f" {st.get('phase')} servo {st.get('servo')}"
    _label(img, head, (3, int(13 * size[0] / 320)), scale)
    if label:
        _label(img, label[:52], (3, size[1] - 5), scale)
    return img


def _sheet(tiles: list, cols: int):
    import numpy as np

    h, w = tiles[0].shape[:2]
    rows = -(-len(tiles) // cols)
    out = np.full((rows * h, cols * w, 3), 30, np.uint8)
    for k, t in enumerate(tiles):
        r, c = divmod(k, cols)
        out[r * h : (r + 1) * h, c * w : (c + 1) * w] = t
    return out


def _timeline(rp: Replay, keys: list[tuple[float, str]], path: Path) -> None:
    """阶段色带 + 指令、置信度、框高、舵机方位 / 车头朝向；竖虚线编号 = keys.jpg 里的编号。"""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch

    rel = lambda t: t - rp.t0  # noqa: E731
    fig, ax = plt.subplots(
        4, 1, figsize=(12, 8.5), sharex=True, gridspec_kw={"height_ratios": [1.2, 2, 2, 2]}
    )
    seen: dict[str, str] = {}
    for a, b in zip(rp.states, [*rp.states[1:], None]):
        end = min(b["t"] if b else a["t"] + 0.5, a["t"] + 1.0)
        color = PHASE_COLORS.get(a.get("phase"), "#bbbbbb")
        ax[0].axvspan(rel(a["t"]), rel(end), color=color, lw=0)
        seen.setdefault(str(a.get("phase")), color)
    marks = {"rot_left": ("<", 0.75), "rot_right": (">", 0.75), "forward": ("^", 0.45),
             "back": ("v", 0.45), "left": ("<", 0.45), "right": (">", 0.45)}  # fmt: skip
    for c in rp.cmds:
        if c.motion:
            m, y = marks[c.motion]
            ax[0].plot(rel(c.t), y, m, color="black", ms=4)
    bad = [rel(c.t) for c in rp.cmds if not c.ok]
    if bad:
        ax[0].plot(bad, [0.15] * len(bad), "x", color="red", ms=4)
    handles = [Patch(color=c, label=p) for p, c in seen.items()]
    handles.append(Patch(color="red", label="command failed (x)"))
    ax[0].legend(handles=handles, ncol=9, fontsize=7, loc="lower left", bbox_to_anchor=(0, 1.0),
                 frameon=False)  # fmt: skip
    ax[0].set_yticks([0.45, 0.75], ["move", "turn"], fontsize=7)
    ax[0].set_ylim(0, 1)
    for k, (t, _) in enumerate(keys, 1):
        for a in ax:
            a.axvline(rel(t), color="#888888", lw=0.6, ls=":")
        ax[0].text(rel(t), 0.97, str(k), fontsize=7, ha="center", va="top")
    live = [(rel(s["t"]), s["det"]) for s in rp.states if s.get("det") and s["det_since"] == s["t"]]
    off = [(rel(rp.times[i]), d) for i, d in enumerate(rp.dets) if d and i < len(rp.times)]
    for row, key, lines in (
        (1, "conf", (("min_conf", 0.45), ("track_conf", 0.25))),
        (2, "h", (("close_size", None), ("arrive_box_h", None))),
    ):
        if off:
            ax[row].plot([x for x, _ in off], [d[key] for _, d in off], ".", color="#f2a900",
                         ms=3, label="offline re-run (every frame)")  # fmt: skip
        if live:
            ax[row].plot([x for x, _ in live], [d[key] for _, d in live], "x", color="green",
                         ms=5, label="live (console, new detections)")  # fmt: skip
        for name, default in lines:
            v = rp.cfg(name, default)
            if v:
                ax[row].axhline(v, color="#999999", lw=0.8, ls="--")
                ax[row].text(0, v, f" {name} {v}", fontsize=7, va="bottom")
        ax[row].set_ylim(0, 1.05)
        if off or live:
            ax[row].legend(fontsize=7, loc="upper right")
    ax[1].set_ylabel("confidence")
    ax[2].set_ylabel("box height / frame")
    center, sign = rp.cfg("servo_center", 90), rp.cfg("pan_sign", 1)
    xs = [rel(s["t"]) for s in rp.states]
    pans = [sign * ((s.get("servo") or center) - center) for s in rp.states]
    ax[3].step(xs, pans, where="post", color="#4c78a8")
    ax[3].set_ylabel("camera pan vs car (deg)", color="#4c78a8")
    tw = ax[3].twinx()
    tw.plot(xs, [s.get("heading") or 0 for s in rp.states], color="#e45756", lw=1)
    tw.set_ylabel("car heading, estimated (deg)", color="#e45756")
    how = "exact" if rp.exact else "estimated, about +-1 s"
    if rp.shift:
        how = f"estimated, aligned by detections {rp.shift:+.2f} s"
    ax[3].set_xlabel(f"seconds since recording started (frame times {how})")
    ax[3].set_xlim(0, max(rel(rp.times[-1]) if rp.times else 1, 1))
    kind = "MOCK" if rp.mock else "real car"
    fig.suptitle(f"{rp.video.name} - {kind} - {rp.target}", fontsize=10)
    fig.savefig(path, dpi=100, bbox_inches="tight")
    plt.close(fig)


def _csv(rp: Replay, path: Path) -> None:
    r = lambda v: "" if v is None else round(v, 3)  # noqa: E731
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["frame", "t_s", "phase", "servo", "heading", "message", "live_conf",
                    "live_h", "offline_conf", "offline_h", "offline_cx"])  # fmt: skip
        for i, t in enumerate(rp.times):
            st = rp.state_at(t) or {}
            ld = st.get("det") or {}
            od = (rp.dets[i] if i < len(rp.dets) else None) or {}
            w.writerow([i, round(t - rp.t0, 2), st.get("phase", ""), st.get("servo", ""),
                        st.get("heading", ""), st.get("message", ""), r(ld.get("conf")),
                        r(ld.get("h")), r(od.get("conf")), r(od.get("h")),
                        r(od.get("cx"))])  # fmt: skip


def _rel(p: Path) -> str:
    try:
        return str(p.relative_to(ROOT))
    except ValueError:
        return str(p)


def _summary(rp: Replay, keys: list[tuple[float, str]], out: Path) -> None:
    cell = lambda v: str(v).replace("|", "/")  # noqa: E731
    dur = rp.times[-1] - rp.t0 if rp.times else 0.0
    how = "来自 .times（精确）" if rp.exact else "按文件名和修改时间估（老录像，误差约 ±1 s）"
    if rp.shift:
        how += f"，再按检测框对齐（画面整体挪 {rp.shift:+.2f} s 对上控制台的时间）"
    lines = [
        f"# 复盘 {rp.video.stem}（{'模拟器' if rp.mock else '真车'} · {rp.target}）",
        "",
        f"- 录像：{dur:.1f} s，{len(rp.times)} 帧（{len(rp.times) / max(dur, 1e-6):.1f} 帧/s）；"
        f"每帧时间{how}",
        f"- 运行记录：{_rel(rp.run_dir) if rp.run_dir else '没找到（只有画面）'}",
    ]
    if r := rp.row:
        lines.append(
            f"- 实验总表第 {r.get('#')} 行：{r.get('结果')}，真到达 {r.get('真到达') or '—'}，"
            f"停车 {r.get('停车 cm') or '—'} cm，"
            f"碰撞 {r.get('碰撞') if r.get('碰撞') is not None else '—'}，"
            f"备注：{r.get('备注') or '—'}"
        )
    if not rp.dets:
        lines.append("- 离线检测：没跑（加了 --no-detect，或者是模拟器录像）")
    lines += ["", "## 关键数字", "", "| 项 | 值 |", "|---|---|"]
    lines += [f"| {k} | {cell(v)} |" for k, v in numbers(rp)]
    lines += ["", "## 关键时刻（keys.jpg 和 timeline.png 里的编号）", ""]
    lines += ["| # | 时间 | 阶段 | 发生了什么 |", "|---|---|---|---|"]
    for k, (t, msg) in enumerate(keys, 1):
        st = rp.state_at(t) or {}
        lines.append(f"| {k} | {t - rp.t0:.1f} s | {st.get('phase', '')} | {cell(msg)} |")
    lines += ["", "## 全部事件（巡检 / 找人偶说的话）", ""]
    lines += [f"- {t - rp.t0:6.1f} s  {m}" for t, m in rp.notes[:200]]
    lines += ["", "图：keys.jpg（绿框 = 当时控制台看到的，黄框 = 离线重跑）"
              "· strip.jpg（等间隔总览）· timeline.png；逐帧数据：frames.csv", ""]  # fmt: skip
    (out / "summary.md").write_text("\n".join(lines))


def _detector(target: str):
    import os

    os.environ.setdefault("YOLO_OFFLINE", "1")  # 现场没网：ultralytics 联网检查会卡约 60 s
    from .targets import get_target
    from .vision import build_detector

    return build_detector(get_target(target).detector)


def _read_frames(rp: Replay, want: set[int], det) -> dict:
    """读一遍录像：想要的那几帧留下来做拼图；有检测器就每帧重跑一遍。"""
    import cv2

    keep, cap, i = {}, cv2.VideoCapture(str(rp.video)), 0
    if det is not None:
        rp.dets = []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        if det is not None:
            b = max(det.detect(frame), key=lambda d: d.conf, default=None)
            rp.dets.append(
                None if b is None else {"cx": b.cx, "cy": b.cy, "w": b.w, "h": b.h, "conf": b.conf}
            )
        if i in want:
            keep[i] = frame
        i += 1
    cap.release()
    return keep


def write(rp: Replay, out: Path | None = None, detect: bool = True) -> Path:
    """出全部结果，返回文件夹（默认 captures/replays/<录像名>/）。模拟器录像不跑检测。"""
    import cv2

    out = out or OUT / rp.video.stem
    out.mkdir(parents=True, exist_ok=True)
    if detect and not rp.mock:
        _read_frames(rp, set(), _detector(rp.target))  # 第一遍：每帧重跑检测
        # 按检测框对齐：老录像帧时间是估的（偏差大），新录像只差状态快照的延迟（≤ 1 s）
        rp.shift = fit_shift(rp, *((0.0, 1.0) if rp.exact else (-0.5, 2.5)))
        rp.times = [t + rp.shift for t in rp.times]
    keys = key_moments(rp)
    dur = rp.times[-1] - rp.t0 if rp.times else 0.0
    gap = max(2.0, dur / 24)  # 总览最多约 25 张
    strip = sorted({rp.frame_at(rp.t0 + k * gap) for k in range(int(dur // gap) + 1)})
    want = {rp.frame_at(t) for t, _ in keys} | set(strip)
    frames = _read_frames(rp, want, None)  # 第二遍：只取要放进拼图的帧
    if frames:
        tiles = [
            _tile(rp, frames[i], i, f"#{k} {m}")
            for k, (t, m) in enumerate(keys, 1)
            if (i := rp.frame_at(t)) in frames
        ]
        q = [cv2.IMWRITE_JPEG_QUALITY, 80]
        cv2.imwrite(str(out / "keys.jpg"), _sheet(tiles, 4), q)
        small = [_tile(rp, frames[i], i, "", (213, 160)) for i in strip if i in frames]
        cv2.imwrite(str(out / "strip.jpg"), _sheet(small, 6), q)
    _timeline(rp, keys, out / "timeline.png")
    _csv(rp, out / "frames.csv")
    _summary(rp, keys, out)
    return out
