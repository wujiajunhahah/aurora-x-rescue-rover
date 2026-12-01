"""实验总表：每一次搜索（演示的一轮、real_car_session 的一次）追加一行，所有工具写同一个地方。

    captures/experiments/log.jsonl   机器读（一行一个 JSON）
    captures/experiments/LOG.md      人看（同样的内容，表格，新的在下）

一行：编号、时间、工具、目标、阶段、结果、真到达没有、用时、几秒看到目标、
停车时离目标几 cm、碰撞次数、你的备注、视频文件、详细记录文件夹。
真到达 / 停车距离 / 碰撞是现场的人答的（find.py 每轮问）；模拟器演练不记。
视频在 captures/recordings/，详细记录（事件、画面、控制台日志）在「文件夹」那一列。都不入库。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from .console_client import ROOT

DIR = ROOT / "captures" / "experiments"
COLS = [
    "#",
    "时间",
    "工具",
    "目标",
    "阶段",
    "结果",
    "真到达",
    "用时 s",
    "看到 s",
    "停车 cm",
    "碰撞",
    "备注",
    "视频",
    "文件夹",
]


def record(
    tool: str,
    target: str,
    result: str | None,
    seconds: float | None,
    folder: Path | str,
    video: str | None = None,
    found_s: float | None = None,
    bumps: float | None = None,
    note: str = "",
    stage: int | None = None,
    arrived: bool | None = None,
    stop_cm: float | None = None,
    **extra,
) -> int:
    """追加一行，返回编号。任何一步出错都不能影响搜索本身，所以只写文件、不抛别的异常。"""
    DIR.mkdir(parents=True, exist_ok=True)
    log = DIR / "log.jsonl"
    n = sum(1 for _ in log.open()) + 1 if log.exists() else 1
    folder = Path(folder)
    row = {
        "#": n,
        "时间": time.strftime("%Y-%m-%d %H:%M:%S"),
        "工具": tool,
        "目标": target,
        "阶段": stage,
        "结果": result or "—",
        "真到达": {True: "是", False: "否"}.get(arrived),
        "用时 s": seconds,
        "看到 s": found_s,
        "停车 cm": stop_cm,
        "碰撞": bumps,
        "备注": note or "",
        "视频": video or "",
        "文件夹": str(folder.relative_to(ROOT)) if folder.is_absolute() else str(folder),
        **extra,
    }
    with log.open("a") as f:
        f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    _render()
    return n


def _render() -> None:
    rows = [json.loads(x) for x in (DIR / "log.jsonl").read_text().splitlines() if x.strip()]
    cell = lambda v: "" if v is None else str(v).replace("|", "/")  # noqa: E731
    lines = [
        "# 实验总表（每次搜索一行，自动生成，别手改；改 log.jsonl）",
        "",
        "| " + " | ".join(COLS) + " |",
        "|" + "---|" * len(COLS),
    ]
    lines += ["| " + " | ".join(cell(r.get(c)) for c in COLS) + " |" for r in rows]
    (DIR / "LOG.md").write_text("\n".join(lines) + "\n")
