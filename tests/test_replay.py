"""复盘（replay）：帧时间、指令解析、看过的方向、检测框对齐、录像的每帧时间文件。"""

import json
import os
import time
from pathlib import Path

import pytest

from search_car import replay as R

STAMP = "20261201_120000"
T0 = time.mktime(time.strptime(STAMP, "%Y%m%d_%H%M%S"))
DET = {"cx": 0.5, "cy": 0.5, "w": 0.2, "h": 0.6, "conf": 0.7}


def _run_dir(tmp_path: Path) -> Path:
    """一次假的控制台运行记录：扫描 → 确认 → 对准，中间一条指令发不出去，最后跟丢。"""
    d = tmp_path / "runs" / time.strftime("%Y%m%d_%H%M%S", time.localtime(T0 - 5))
    d.mkdir(parents=True)

    def state(t, phase, heading=0.0, det=None):
        return {"t": T0 + t, "kind": "state", "phase": phase, "servo": 72, "heading": heading,
                "det": det}  # fmt: skip

    ev = [
        {"t": T0 + 0.1, "kind": "run_start", "target": "mannequin-cv"},
        state(0.5, "SCAN"),
        state(2.0, "CONFIRM", det=DET),
        {"t": T0 + 2.1, "kind": "log", "msg": "patrol: Target confirmed at -5 deg"},
        {"t": T0 + 2.2, "kind": "log", "msg": "$5,70,0,0# ok"},
        state(3.0, "ALIGN", -5.0, DET),
        state(4.5, "ALIGN", -5.0, DET),
        {"t": T0 + 4.6, "kind": "log", "msg": "$U15# FAILED (timeout)"},
        {"t": T0 + 4.8, "kind": "log", "msg": "patrol: Target lost while aligning"},
        {"t": T0 + 5.0, "kind": "run_end", "result": "ABORTED", "elapsed_s": 4.9, "message": "x"},
    ]
    (d / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in ev))
    cfg = {"servo_center": 72, "pan_sign": 1, "hfov_deg": 60, "min_conf": 0.45}
    meta = {"mock": False, "target": "mannequin-cv", "patrol_config": cfg}
    (d / "meta.json").write_text(json.dumps(meta))
    return d


def test_frame_times_prefer_the_times_file(tmp_path):
    v = tmp_path / f"rec_{STAMP}.avi"
    v.write_bytes(b"")
    v.with_suffix(".times").write_text(f"{T0 + 0.3}\n{T0 + 0.5}\n{T0 + 1.4}\n")
    assert R.frame_times(v, 3) == ([T0 + 0.3, T0 + 0.5, T0 + 1.4], True)


def test_frame_times_are_spread_evenly_without_it(tmp_path):
    v = tmp_path / f"rec_{STAMP}.avi"
    v.write_bytes(b"")
    os.utime(v, (T0 + 10, T0 + 10))
    times, exact = R.frame_times(v, 5)
    assert not exact and times == pytest.approx([T0 + 1, T0 + 3, T0 + 5, T0 + 7, T0 + 9])


def test_commands_are_parsed_from_the_console_log():
    c = R.parse_cmd(1.0, "$6,563,0,0# ok")
    assert (c.motion, c.ms, c.ok) == ("rot_right", 563, True)
    c = R.parse_cmd(2.0, "$U15# FAILED (timeout)")
    assert (c.motion, c.ok) == (None, False)
    assert R.parse_cmd(3.0, "$7,0,0,0# ok").motion is None  # 停车不算一个动作


def test_coverage_reports_the_directions_never_looked_at():
    # 舵机中心 72、视场 60°：车头 0° 看一眼、右转 90° 再看一眼 → 没看过 30°~60° 和 120°~330°
    states = [{"phase": "SCAN", "servo": 72, "heading": h} for h in (0, 90)]
    bins = R.coverage(states, center=72, sign=1, hfov=60)
    assert sum(bins) * 5 == 120
    assert R.gaps(bins) == [(30, 60), (120, 330)]
    assert R.gaps([True] * 72) == [] and R.gaps([False] * 72) == [(0, 360)]


def test_run_log_lines_up_with_the_video(tmp_path):
    d = _run_dir(tmp_path)
    rp = R.Replay(tmp_path / f"rec_{STAMP}.avi", [T0 + i * 0.2 for i in range(30)], exact=True)
    assert R.find_run_dir(rp.times[0], rp.times[-1], tmp_path / "runs") == d
    R.read_run(rp, d)
    assert rp.state_at(T0 + 2.3)["phase"] == "CONFIRM"
    assert rp.live_det(T0 + 2.3) == DET  # 刚检到
    assert rp.live_det(T0 + 4.6) is None  # 快照里还是 2.0 s 那个框：是旧的，不画
    assert [c.motion for c in rp.cmds] == ["rot_left", None]
    keys = [m for _, m in R.key_moments(rp)]
    assert "-> CONFIRM" in keys and "Target lost while aligning" in keys and "$U15# FAILED" in keys
    nums = dict(R.numbers(rp))
    assert nums["跟丢"].startswith("1 次") and nums["指令发不出去"].startswith("1 次")


def test_frames_are_shifted_until_the_boxes_line_up():
    """老录像的帧时间估早了 1 s：拿当时检到的框和离线重跑的框一对，就能找回这 1 s。"""
    rp = R.Replay(Path(f"rec_{STAMP}.avi"), [1000 + i * 0.2 for i in range(100)], exact=False)
    rp.dets = [
        {"cx": 0.1 + 0.008 * i, "cy": 0.5, "w": 0.2, "h": 0.5 + 0.004 * i, "conf": 0.8}
        for i in range(100)
    ]
    for k in range(5, 18):  # 控制台时间 t 检到的框 = 估计时间 t - 1 s 的那一帧
        t = 1000.0 + k
        det = rp.dets[round((t - 1.0 - 1000) / 0.2)]
        rp.states.append({"t": t, "phase": "ALIGN", "det": dict(det), "det_since": t})
    rp._st = [s["t"] for s in rp.states]
    assert R.fit_shift(rp, -0.5, 2.5) == pytest.approx(1.0, abs=0.06)
    assert R.fit_shift(R.Replay(Path("x.avi"), rp.times, False), -0.5, 2.5) == 0.0  # 没框不挪


def test_write_makes_every_file(tmp_path):
    cv2 = pytest.importorskip("cv2")
    pytest.importorskip("matplotlib")
    import numpy as np

    _run_dir(tmp_path)
    v = tmp_path / f"rec_{STAMP}.avi"
    w = cv2.VideoWriter(str(v), cv2.VideoWriter_fourcc(*"MJPG"), 7.0, (320, 240))
    for i in range(30):
        w.write(np.full((240, 320, 3), 8 * i, np.uint8))
    w.release()
    v.with_suffix(".times").write_text("".join(f"{T0 + i * 0.2}\n" for i in range(30)))
    rp = R.load(v, row={}, runs=tmp_path / "runs")
    out = R.write(rp, tmp_path / "out", detect=False)
    for f in ("summary.md", "keys.jpg", "strip.jpg", "timeline.png", "frames.csv"):
        assert (out / f).exists(), f
    text = (out / "summary.md").read_text()
    assert "指令发不出去 | 1 次" in text and "来自 .times（精确）" in text


def test_recorder_writes_one_time_per_frame(tmp_path):
    cv2 = pytest.importorskip("cv2")
    import numpy as np

    from search_car.camera import Recorder

    class Hub:
        def listen(self, fn):
            pass

        def unlisten(self, fn):
            pass

    rec = Recorder(Hub(), tmp_path)
    path = rec.start()
    jpeg = cv2.imencode(".jpg", np.zeros((240, 320, 3), np.uint8))[1].tobytes()
    for _ in range(3):
        rec._on_frame(jpeg)
    rec.stop()
    times = [float(x) for x in path.with_suffix(".times").read_text().split()]
    assert len(times) == 3 and times == sorted(times)
