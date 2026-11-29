"""两种方案都用的步骤：环境记录、旧巡检基线。"""

# ruff: noqa: E501  中文长句不拆行，读起来更清楚
from __future__ import annotations

import json
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

from search_car.console_client import CAMERA, ROOT, preflight

from .catalog import DEPTH_STEPS, TARGET
from .session import Session, run_tool


def step_env(s: Session, d: Path) -> dict:
    res: dict = {}
    git = lambda *a: subprocess.run(  # noqa: E731
        ["git", *a], cwd=ROOT, capture_output=True, text=True
    ).stdout.strip()
    res["git"] = {"commit": git("rev-parse", "HEAD"), "branch": git("branch", "--show-current")}
    res["git"]["dirty_files"] = [ln[3:] for ln in git("status", "--short").splitlines()]
    res["python"], res["platform"] = sys.version.split()[0], platform.platform()
    for name in ("patrol.json", "targets.json"):
        p = ROOT / "config" / name
        if p.exists():
            shutil.copy(p, d / name)
    res["config_copied"] = sorted(x.name for x in d.glob("*.json"))
    if s.args.mock:
        res["network"] = ["mock"]
    else:
        res["network"] = preflight()  # 走 utun 会直接退出（SystemExit）
        route = subprocess.run(["route", "-n", "get", CAMERA], capture_output=True, text=True)
        (d / "route.txt").write_text(route.stdout)
    if DEPTH_STEPS & set(s.names):
        t0 = time.monotonic()
        import numpy as np

        s.depth_model().estimate(np.zeros((240, 320, 3), np.uint8))  # 离线加载 + 预热
        res["depth_model_load_s"] = round(time.monotonic() - t0, 1)
        print(f"    深度模型离线加载 OK（{res['depth_model_load_s']} s）")
    return res


def step_patrol(s: Session, d: Path) -> dict:
    s.stop_console()
    if not s.gate(
        "基线：旧巡检（空地，不避障）找人偶 × 1",
        "空地，人偶放在车前方 1~2 m、偏左或偏右；装膜。工具会再问一次回车。",
    ):
        return {"status": "skipped"}
    t0 = time.time()
    extra = ["--mock", "--yes"] if s.args.mock else []
    tool = str(ROOT / "tools" / "real_car_session.py")
    code = run_tool([tool, "--target", TARGET, "--trials", "1", *extra], d / "out.txt")
    res: dict = {"exit": code}
    new = sorted(
        p
        for p in (ROOT / "captures" / "sessions").glob("session_*")
        if p.is_dir() and p.stat().st_mtime > t0
    )
    if new:
        res["session_dir"] = str(new[-1].relative_to(ROOT))
        sj = new[-1] / "summary.json"
        if sj.exists():
            res["search"] = json.loads(sj.read_text()).get("steps", {}).get("search")
    return res
