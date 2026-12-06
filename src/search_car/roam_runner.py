"""网页控制台的「避障搜索」：在后台线程里跑 Roam，给网页 start / stop / status。

只做三件事：起线程、转发状态、一轮结束后在实验总表（explog）记一行。搜索逻辑在 roam.py。
Roam 经 HTTP 访问控制台自己（和终端工具走同一套接口），所以这里只需要控制台的地址。
"""

from __future__ import annotations

import threading
import time

from . import explog
from .console_client import ROOT
from .roam import Roam
from .settings import load_roam_config


class RoamRunner:
    def __init__(self, target: str, mock: bool = False):
        self.target = target
        self.log = not mock  # 模拟器演练不记进实验总表
        self.calibrated = not mock  # 模拟器不读真车标定（和模拟控制台一致）
        self.roam: Roam | None = None
        self.thread: threading.Thread | None = None
        self.rounds = 0
        self.last: dict = {}  # 上一轮的结果（网页显示）
        self.error = ""
        self._lock = threading.Lock()  # 两个页面同时点开始：查「在跑吗」和起线程之间不能插进第二个

    @property
    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    @property
    def active(self) -> bool:
        """在跑而且没被叫停（叫停或跑完以后，线程还要收尾一小会儿：停车、停录像、记总表）。"""
        return self.running and self.roam is not None and self.roam.active

    def join(self, timeout: float) -> None:
        if self.thread is not None:
            self.thread.join(timeout)

    def start(self, base: str, override: int | None = None, **options) -> bool:
        """override：网页点开始那一刻控制台的全停计数。从这一刻到 Roam 领令牌之间还有一小段，
        这期间的急停 / 停止也算这一轮被控制台停的（浸泡测试抓到过）。
        """
        with self._lock:
            if self.running:
                return False
            folder = ROOT / "captures" / "sessions" / time.strftime("web_%Y%m%d_%H%M%S")
            cfg = load_roam_config(self.target, calibrated=self.calibrated, **options)
            self.roam = Roam(base, cfg, folder / "frames", override0=override)
            self.error = ""
            self.thread = threading.Thread(
                target=self._run, args=(folder,), name="roam", daemon=True
            )
            self.thread.start()
            return True

    def stop(self) -> None:
        if self.roam is not None:
            self.roam.stop()

    def status(self) -> dict:
        live = self.roam.status() if self.roam is not None else {"phase": "IDLE", "events": []}
        return {
            "running": self.running,
            "active": self.active,
            "rounds": self.rounds,
            "last": self.last,
            "error": self.error,
            **live,
        }

    def _run(self, folder) -> None:
        roam = self.roam
        try:
            r = roam.run()
        except Exception as exc:  # noqa: BLE001  搜索出错不能拖垮控制台
            self.error = f"{type(exc).__name__}: {exc}"[:200]
            return
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "events.txt").write_text("\n".join(r.events))
        self.rounds += 1
        last = {
            "result": r.result,
            "seconds": r.seconds,
            "found_s": r.found_s,
            "video": r.video,
            "stage": roam.cfg.stage,
            "reason": r.stop_reason,
            "failed": r.failed,
        }
        if not self.log:
            self.last = {"n": None, **last}
            return
        n = explog.record(
            "web console",
            self.target,
            r.result or "STOPPED",
            r.seconds,
            folder,
            video=r.video,
            found_s=r.found_s,
            note=r.stop_reason,
            stage=roam.cfg.stage,
            turns=r.turns,
            stations=r.stations,
            handoffs=r.handoffs,
        )
        self.last = {"n": n, **last}
