"""会话：交互（问操作员、确认安全）、写盘（session.json + report.md）、管理会动车的控制台。"""

# ruff: noqa: E501  中文长句不拆行，读起来更清楚
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

from search_car.console_client import (
    ROOT,
    api,
    frame_jpeg,
    start_console,
    stop_console,
    wait_for_detector,
    wait_for_stream,
)

from .catalog import TARGET, WALL_DELTA_DEFAULT
from .report import render_report

PY = sys.executable


class Quit(Exception):
    """操作员输入 q：结束整个会话（照样写报告）。"""


class Session:
    def __init__(self, out: Path, args):
        self.out, self.args = out, args
        self.data: dict = {
            "started": time.strftime("%Y-%m-%d %H:%M:%S"),
            "mock": args.mock,
            "args": vars(args),
            "steps": {},
        }
        self.console: subprocess.Popen | None = None
        self.base = ""
        self.depth = None
        self.names: list[str] = []
        self.wall_delta = getattr(args, "wall", WALL_DELTA_DEFAULT)

    # ---------- 交互 ----------
    def ask(self, prompt: str, mock):
        """问操作员一个值；--yes 时直接用 mock 值（并在记录里标出来）。"""
        if self.args.yes:
            print(f"    {prompt}{mock}（演练值）")
            return mock
        return input(f"    {prompt}").strip()

    def ask_num(self, prompt: str, mock: float) -> float | None:
        while True:
            ans = self.ask(prompt, mock)
            if ans in ("", None):
                return None
            try:
                return float(ans)
            except ValueError:
                print("    要输入数字（回车 = 没量）")

    def gate(self, title: str, setup: str) -> bool:
        """开始一步前：说明怎么摆、确认安全。返回 False = 跳过；q 抛 Quit。"""
        print(f"\n>>> {title}\n    {setup}")
        if self.args.yes:
            return True
        ans = input("    回车 = 开始 · s = 跳过 · q = 结束会话：").strip().lower()
        if ans.startswith("q"):
            raise Quit
        return not ans.startswith("s")

    # ---------- 写盘 ----------
    def save(self) -> None:
        self.data["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        (self.out / "session.json").write_text(
            json.dumps(self.data, indent=2, ensure_ascii=False, default=str)
        )
        (self.out / "report.md").write_text(render_report(self.data))

    # ---------- 导航用控制台（会动车） ----------
    def ensure_console(self) -> str:
        if self.console is not None:
            api(self.base, "/api/reset", {})  # 上一步急停过：操作员已确认安全才走到这里
            return self.base
        cdir = self.out / "console"
        cdir.mkdir(exist_ok=True)
        self.console, self.base = start_console(
            cdir / "console_stdout.txt", "--target", TARGET, "--log", mock=self.args.mock
        )
        print("    等控制台连上小车画面（最多 30 s）…", flush=True)
        if not wait_for_stream(self.base):
            raise RuntimeError("控制台起来了但没有画面：看 console/console_stdout.txt")
        print("    等检测模型加载…", flush=True)
        wait_for_detector(self.base)
        st = api(self.base, "/api/status")
        self.data.setdefault("console", []).append(
            {
                "at": time.strftime("%H:%M:%S"),
                "run_dir": st.get("run_dir"),
                "video_fps": st["stream"].get("fps"),
                "link_latency_ms": st["link"].get("latency_ms"),
                "detector": st["detector"].get("state"),
                "patrol_config": st["patrol_config"],
            }
        )
        print(f"    控制台 {self.base}（浏览器打开能看画面）", flush=True)
        return self.base

    def stop_console(self) -> None:
        """换别的工具（它们自己起控制台）前先关掉：摄像头同时只服务一个视频连接。"""
        if self.console is None:
            return
        try:
            run_dir = api(self.base, "/api/status").get("run_dir")
            if run_dir and (ROOT / run_dir).exists():
                shutil.copytree(ROOT / run_dir, self.out / "console" / "run", dirs_exist_ok=True)
        except OSError:
            pass
        stop_console(self.console)  # 控制台收尾会先发停车
        self.console = None

    def estop(self) -> None:
        if self.console is not None:
            try:
                api(self.base, "/api/estop", {})
            except OSError:
                pass

    def depth_model(self):
        if self.depth is None:
            from search_car.nav.depth import DepthConfig, DepthModel

            self.depth = DepthModel(DepthConfig())
        return self.depth

    def pulse(self, motion: str, ms: int) -> None:
        r = api(self.base, "/api/pulse", {"motion": motion, "ms": ms})
        if not r.get("ok"):
            raise RuntimeError(f"pulse refused: {r}")
        t_end = time.monotonic() + ms / 1000 + 3
        time.sleep(ms / 1000)
        while time.monotonic() < t_end:
            if api(self.base, "/api/status")["control"]["want"] == "STOP":
                break
            time.sleep(0.05)
        time.sleep(0.4)

    def frame(self, path: Path) -> None:
        path.write_bytes(frame_jpeg(self.base))


def run_tool(args: list[str], log: Path) -> int:
    """跑一个现成工具：输入输出直接接终端（它自己会提问），同时把输出抄一份。"""
    cmd = [PY, "-u", *args]
    print(f"    $ {' '.join(Path(a).name if a.endswith('.py') else a for a in cmd[2:])}")
    with open(log, "w") as f:
        p = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        # 按块转发而不是按行：提问（"按回车开始："）不带换行，按行读会一直憋着不显示
        for chunk in iter(lambda: p.stdout.read1(4096), b""):
            sys.stdout.buffer.write(chunk)
            sys.stdout.flush()
            f.write(chunk.decode(errors="replace"))
        return p.wait()
