"""运行记录与报告：写进去的东西能被报告读出来，异常规则能抓到典型问题。"""

import importlib.util
import json
from pathlib import Path

from search_car.runlog import RunLogger

_spec = importlib.util.spec_from_file_location(
    "run_report", Path(__file__).resolve().parents[1] / "tools" / "run_report.py"
)
run_report = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run_report)


def _session(tmp_path, lines):
    log = RunLogger(tmp_path, {"target": "bottle"})
    log.event("run_start", target="bottle")
    for kind, data in lines:
        log.event(kind, **data)
    log.event("run_end", result="ARRIVED", message="Arrived", elapsed_s=30.0)
    log.run_summary({"result": "ARRIVED"})
    log.close()
    return log.dir


def test_report_reads_a_session_and_flags_problems(tmp_path):
    d = _session(
        tmp_path,
        [
            ("log", {"msg": "$6,250,0,0# FAILED"}),
            ("log", {"msg": "patrol: Target spotted while turning, stopped (predicted +10 deg)"}),
            ("log", {"msg": "patrol: Target confirmed at +40 deg"}),
            ("log", {"msg": "patrol: Turn rate x2.10 vs calibration"}),
            ("log", {"msg": "patrol: Target lost while aligning"}),
            ("state", {"phase": "ALIGN", "latency_ms": 400, "frame_age": 0.1}),
            ("state", {"phase": "ALIGN", "latency_ms": 90, "frame_age": 0.1}),
        ],
    )
    assert json.loads((d / "meta.json").read_text())["target"] == "bottle"
    assert (d / "run_1.json").exists()
    _, events = run_report.load(d)
    runs = run_report.split_runs(events)
    assert len(runs) == 1
    s = run_report.summarize(runs[0])
    assert s["result"] == "ARRIVED"
    flags = " ".join(s["anomalies"])
    for key in ("commands", "latency", "turn rate", "lost target", "prediction"):
        assert key in flags, (key, flags)


def test_clean_run_has_no_anomalies(tmp_path):
    d = _session(
        tmp_path,
        [
            ("log", {"msg": "patrol: Target confirmed at +12 deg"}),
            ("log", {"msg": "patrol: Turn rate x1.02 vs calibration"}),
            ("state", {"phase": "SCAN", "latency_ms": 60, "frame_age": 0.1}),
        ],
    )
    _, events = run_report.load(d)
    assert run_report.summarize(run_report.split_runs(events)[0])["anomalies"] == []
