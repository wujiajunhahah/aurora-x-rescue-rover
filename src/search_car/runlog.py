"""运行记录：每次启动控制台建一个文件夹，把指令、巡检事件、标定、状态快照都记下来，方便回看和迭代。

    captures/runs/<YYYYmmdd_HHMMSS>/
        meta.json      这次的配置：目标、画面翻转、巡检参数、代码版本
        events.jsonl   一行一条 JSON：{"t": 时间戳, "kind": 类别, ...}
        run_<n>.json   每次巡检结束时的摘要（结果、用时、事件、当时的参数）

类别：log（指令收发与巡检日志）、calibration、state（巡检中每 0.5 s 的快照）、run_start、run_end。
`tools/run_report.py` 读这些文件生成报告并标出异常。
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import threading
import time
from pathlib import Path


def _git_version(root: Path) -> str:
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "describe", "--always", "--dirty"],
            capture_output=True,
            text=True,
            timeout=2,
        )
        return out.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _src_hash(root: Path) -> str:
    """电脑端代码的指纹：git 版本带 -dirty 时，靠它分清这次跑的到底是哪份代码。"""
    h = hashlib.sha1()
    for f in sorted((root / "src" / "search_car").glob("*.py")):
        h.update(f.read_bytes())
    return h.hexdigest()[:10]


class RunLogger:
    """线程安全、追加写入；任何写入失败都不能影响开车。"""

    def __init__(self, root: Path, meta: dict, repo: Path | None = None):
        self.dir = root / time.strftime("%Y%m%d_%H%M%S")
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._f = open(self.dir / "events.jsonl", "a", encoding="utf8")  # noqa: SIM115
        self.runs = 0
        meta = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), **meta}
        if repo is not None:
            meta["version"], meta["src_hash"] = _git_version(repo), _src_hash(repo)
        self._write_json("meta.json", meta)

    def event(self, kind: str, **data) -> None:
        line = json.dumps({"t": round(time.time(), 3), "kind": kind, **data}, ensure_ascii=False)
        with self._lock:
            try:
                self._f.write(line + "\n")
                self._f.flush()
            except (OSError, ValueError):
                pass

    def run_summary(self, summary: dict) -> Path:
        self.runs += 1
        name = f"run_{self.runs}.json"
        self._write_json(name, summary)
        return self.dir / name

    def close(self) -> None:
        with self._lock:
            try:
                self._f.close()
            except OSError:
                pass

    def _write_json(self, name: str, data: dict) -> None:
        try:
            (self.dir / name).write_text(
                json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf8"
            )
        except OSError:
            pass
