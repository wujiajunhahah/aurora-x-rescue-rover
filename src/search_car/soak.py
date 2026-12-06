"""压力测试（浸泡）：模拟器控制台 + 随机操作 + 故障注入，一直查不变量（docs/TELEOP_GOAL.md S7）。

一个进程里起模拟器控制台（和 tests/test_teleop.py 一样），三个线程：

- 操作员：像人一样乱点——开始检索 / 避障、停止、Esc、换模式、按住开车（有时不松手就关了页面）、轻点、
  小步、转摄像头、急停 / 解除、页面失焦发的「松手」、过期令牌、两个页面同时点开始、标定、手动巡航 /
  巡检、发呆让一轮自己跑完；
- 故障：丢包、延迟、断网几秒、画面卡住，一次一种，几秒后恢复；
- 监视：每 50 ms 查一遍下面的不变量。

  I1 每个请求都有 JSON 回答：200，或者说得清原因的 409（没有 500、没有异常、没有超时）
  I2 /api/status 每次 1 s 内回答
  I3 急停：链路好时 0.5 s 内车停（再加指令延迟）；丢包 / 断网时固件看门狗兜底，1.2 s 内停；
     急停期间开不动、开始不了、车不再动
  I4 同时最多一个找人偶线程；两个页面同时点开始只开一个；标定和找人偶不同时
  I5 灯语合法；急停一会儿以后一定是琥珀色；「到达」灯只在巡检真的到达时亮（D-007）
  I6 没人让车动（没有自动任务、没有按住、没有脉冲）超过 1.2 s（再加指令延迟），车就停着
  I7 最后全停：任务结束、令牌收回、车停、灯灭
  I8 后台线程没有没接住的异常；控制器、找人偶没报错
"""

from __future__ import annotations

import json
import random
import shutil
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import ThreadingHTTPServer
from pathlib import Path

from . import roam_runner
from .protocol import Motion
from .roam_runner import RoamRunner
from .server import App, Handler

LIGHTS = {"off", "search", "found", "approach", "arrived", "stopped"}
# 说得清原因的拒绝（一次只有一个任务、急停锁住、看不见就不走……），网页都会翻译出来
REFUSALS = {
    "another task is running",
    "already running",
    "no video",
    "emergency stop is active",
    "detector not ready",
    "taken over",
    "stop the patrol first",
}
MOVES = ("forward", "backward", "left", "right", "rotate_left", "rotate_right")
IR_KEYS = (Motion.FORWARD, Motion.BACKWARD, Motion.STRAFE_LEFT, Motion.ROTATE_RIGHT, Motion.STOP)
OPS = {  # 操作员的操作：权重
    "start": 4,
    "stop": 2,
    "esc": 1,
    "mode": 1,
    "hold": 4,
    "tap": 1,
    "pulse": 1,
    "servo": 1,
    "estop": 1.5,
    "beacon": 1,
    "stale": 1,
    "double": 1,
    "calibrate": 0.5,
    "cruise": 0.5,
    "patrol": 0.5,
    "wait": 2,
    "ir": 3,
}
FAULTS = {"loss": "丢包", "delay": "延迟", "down": "断网", "stall": "画面卡住"}
QUIET_S = 1.2  # 没人让车动以后多久车必须停着（控制台心跳 0.4 s、固件看门狗 0.6 s，再留余量）
MAX_VIOLATIONS = 100


@dataclass
class Report:
    seconds: float = 0.0
    seed: int = 0
    ops: Counter = field(default_factory=Counter)
    faults: Counter = field(default_factory=Counter)
    replies: Counter = field(default_factory=Counter)  # "200" / "409 no video" …
    endings: Counter = field(default_factory=Counter)  # 每轮怎么结束的
    estops: list[tuple[float, bool]] = field(default_factory=list)  # (按下到车停几秒, 当时链路不好)
    status_max_s: float = 0.0
    violations: list[str] = field(default_factory=list)
    more: int = 0  # 超出 MAX_VIOLATIONS 没记下的条数

    @property
    def ok(self) -> bool:
        return not self.violations

    def summary(self) -> str:
        def top(c: Counter, n: int = 8) -> str:
            return " · ".join(f"{k} {v}" for k, v in c.most_common(n)) or "–"

        faults = Counter({FAULTS[k]: v for k, v in self.faults.items()})
        good = [s for s, bad in self.estops if not bad]
        poor = [s for s, bad in self.estops if bad]
        verdict = "全部不变量成立" if self.ok else f"违反 {len(self.violations) + self.more} 条"
        lines = [
            f"浸泡 {self.seconds:.0f} s（seed {self.seed}）：{verdict}",
            f"  操作 {sum(self.ops.values())} 次：{top(self.ops, 16)}",
            f"  故障 {sum(self.faults.values())} 次：{top(faults)}",
            f"  跑了 {sum(self.endings.values())} 轮：{top(self.endings)}",
            f"  急停 {len(self.estops)} 次：链路好时最慢 {max(good, default=0):.2f} s，"
            f"丢包 / 断网 / 延迟时最慢 {max(poor, default=0):.2f} s",
            f"  /api/status 最慢 {self.status_max_s:.2f} s",
            f"  回答：{top(self.replies, 10)}",
        ]
        lines += [f"  ✗ {v}" for v in self.violations[:30]]
        if len(self.violations) > 30 or self.more:
            lines.append(f"  …… 还有 {len(self.violations) - 30 + self.more} 条")
        return "\n".join(lines)


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, *args, on_error: Callable[[str], None], **kwargs):
        super().__init__(*args, **kwargs)
        self.on_error = on_error

    def handle_error(self, request, client_address):  # 处理请求时抛了异常（默认只打印到 stderr）
        self.on_error("I8 处理请求出错：" + traceback.format_exc().strip().splitlines()[-1])


class Soak:
    def __init__(self, seconds: float, seed: int, log: Callable[[str], None] | None = print):
        self.seconds, self.log = seconds, log or (lambda _msg: None)
        self.rng, self.fault_rng = random.Random(seed), random.Random(seed + 1)
        self.report = Report(seed=seed)
        self.done = threading.Event()
        self.t0 = time.monotonic()
        self.last_manual = self.last_auto = 0.0  # 最近一次人让车动 / 自动任务在跑（time.monotonic）
        self._seen_errors: set[str] = set()
        self.recent: list[str] = []  # 最近几个操作（说不清怎么结束的轮次附上，方便查）
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 不走代理

    # ---------- 主流程 ----------
    def run(self) -> Report:
        tmp = Path(tempfile.mkdtemp(prefix="soak_"))
        old_root, old_hook = roam_runner.ROOT, threading.excepthook
        roam_runner.ROOT = tmp  # 每轮的帧和事件写到临时目录
        threading.excepthook = self._thread_died
        app = self.app = App("192.168.4.1", mock=True, detector="mock")
        app.recorder.out_dir = tmp / "recordings"
        runner = self.runner = RoamRunner("person", mock=True)
        app.roam_runner = runner
        prev_note = app.ctl.on_note

        def note(msg: str) -> None:
            if msg.startswith("controller error"):
                self.bad(f"I8 {msg}")
            if prev_note:
                prev_note(msg)

        app.ctl.on_note = note
        quiet = {"app": app, "roam": runner, "log_message": lambda *_a: None}
        handler = type("SoakHandler", (Handler,), quiet)
        server = _Server(("127.0.0.1", 0), handler, on_error=self.bad)
        self.base = f"http://127.0.0.1:{server.server_port}"
        threads = [
            threading.Thread(target=server.serve_forever, name="soak-http", daemon=True),
            threading.Thread(target=self._monitor, name="soak-monitor", daemon=True),
            threading.Thread(target=self._faults, name="soak-faults", daemon=True),
        ]
        app.start()
        threads[0].start()
        try:
            if not self._wait(lambda: app.video_ok and app.worker.state == "ready", 20):
                raise RuntimeError("模拟器 20 s 没起来（没有画面或检测器没就绪）")
            self.t0 = time.monotonic()
            for t in threads[1:]:
                t.start()
            self._drive()
            self._clear_faults()
            self.done.set()
            for t in threads[1:]:
                t.join(10)
            self._final()
        finally:
            self.done.set()
            self.report.seconds = time.monotonic() - self.t0
            runner.stop()
            runner.join(5)
            server.shutdown()
            app.close()
            roam_runner.ROOT, threading.excepthook = old_root, old_hook
            shutil.rmtree(tmp, ignore_errors=True)
        return self.report

    def _drive(self) -> None:
        """操作员：先每样操作做一遍（保证都覆盖到，时间到了也做完这一遍），再按权重随机。"""
        first = list(OPS)
        self.rng.shuffle(first)
        names, weights = list(OPS), list(OPS.values())
        next_log = 30.0
        while (t := time.monotonic() - self.t0) < self.seconds or first:
            name = first.pop() if first else self.rng.choices(names, weights)[0]
            self.report.ops[name] += 1
            self.recent = [*self.recent[-3:], f"{t:.1f}s {name}"]
            getattr(self, f"_op_{name}")()
            time.sleep(self.rng.uniform(0.1, 1.2))
            if t >= next_log:
                next_log += 30
                r = self.report
                self.log(
                    f"[{t:4.0f} s] 操作 {sum(r.ops.values())} · 故障 {sum(r.faults.values())} · "
                    f"轮 {sum(r.endings.values())} · 违反 {len(r.violations) + r.more}"
                )

    # ---------- 操作员的操作 ----------
    def _op_start(self) -> None:
        stage = self.rng.choice([0, 0, 1, 2, 3])
        body = {"action": "start", "stage": stage, "seconds": round(self.rng.uniform(4, 25), 1)}
        if stage > 1:
            body.update(leg_m=0.4, area_m=2)
        self.post("/api/roam", body, timeout=10)

    def _op_stop(self) -> None:
        self.post("/api/roam", {"action": "stop"})

    def _op_esc(self) -> None:
        self.post("/api/stop_all", {"reason": "Stopped by user"})

    def _op_mode(self) -> None:
        self.post("/api/stop_all", {"reason": "Mode switch"})

    def _op_hold(self) -> None:
        # 两成不松手：网页直接关了 / 断了，控制台 0.4 s 没心跳自己停
        seconds, release = self.rng.uniform(0.1, 1.5), self.rng.random() < 0.8
        self._hold(self.rng.choice(MOVES), seconds, release)

    def _op_tap(self) -> None:
        self._hold(self.rng.choice(MOVES), 0.05, release=True)

    def _op_pulse(self) -> None:
        ms = self.rng.choice([150, 300, 600])
        self._manual(ms / 1000)
        self.post("/api/pulse", {"motion": self.rng.choice(MOVES), "ms": ms})
        self._manual(ms / 1000)

    def _op_servo(self) -> None:
        self.post("/api/servo", {"angle": self.rng.randint(35, 145)})

    def _op_estop(self) -> None:
        link = self.app.link
        poor = link.fail_p > 0 or link.delay_s > 0 or time.monotonic() < link.down_until
        limit = (1.2 if poor else 0.5) + 2 * link.delay_s
        t0 = time.monotonic()
        self.post("/api/estop")
        stopped = self._wait(lambda: not self._moving(), limit + 2)
        dt = time.monotonic() - t0
        self.report.estops.append((round(dt, 2), poor))
        if not stopped or dt > limit:
            self.bad(f"I3 急停后 {dt:.2f} s 车才停（上限 {limit:.2f} s）")
        # 锁住：开不动、开始不了
        if self.post("/api/hold", {"motion": "forward"})[1].get("ok"):
            self.bad("I3 急停中「按住开车」被接受了")
        if self.post("/api/pulse", {"motion": "rotate_left", "ms": 200})[1].get("ok"):
            self.bad("I3 急停中「小步」被接受了")
        # 遥控器：急停先发 $K0# 锁住。链路差时这条可能没送到（真车上也一样：车听不到控制台，
        # 遥控器就是唯一能开车的东西），这时不算违反
        if not poor and self.app.world.ir_press(Motion.FORWARD):
            self.bad("I3 急停中遥控器还能开车")
        code, reply = self.post("/api/roam", {"action": "start", "stage": 0})
        if code != 409:
            self.bad(f"I3 急停中开始了任务：{code} {reply}")
        end = time.monotonic() + self.rng.uniform(0.3, 2.0)
        while time.monotonic() < end:
            if self._moving():
                self.bad("I3 急停中车又动了")
                break
            time.sleep(0.05)
        self.post("/api/reset")

    def _op_beacon(self) -> None:
        self.post("/api/release")  # 页面失焦 / 切后台时网页自动发的「松手」

    def _op_stale(self) -> None:
        token = 100_000 + self.rng.randint(0, 999)  # 早就作废的令牌（真令牌从 1 往上数）
        code, reply = self.post("/api/pulse", {"motion": "forward", "ms": 200, "token": token})
        if code != 409 or reply.get("error") != "taken over":
            self.bad(f"I1 过期令牌的指令没被拒：{code} {reply}")
        code, reply = self.post("/api/release", {"token": token})
        if not reply.get("ignored"):
            self.bad(f"I1 过期令牌的「松手」没被忽略：{code} {reply}")

    def _op_double(self) -> None:
        """两个页面（或网页 + find.py）几乎同时点开始：只能开一个。"""
        gate, oks = threading.Barrier(2), []

        def press() -> None:
            gate.wait()
            body = {"action": "start", "stage": 0, "seconds": 6}
            oks.append(self.post("/api/roam", body, timeout=10)[1].get("ok"))

        presses = [threading.Thread(target=press) for _ in range(2)]
        for p in presses:
            p.start()
        for p in presses:
            p.join()
        if oks.count(True) > 1:
            self.bad("I4 两个页面同时点开始：两个都开了")

    def _op_calibrate(self) -> None:
        self.post("/api/calibrate", {})

    def _op_cruise(self) -> None:
        self.post("/api/cruise", {"action": "start"})

    def _op_patrol(self) -> None:
        self.post("/api/patrol", {"action": "start", "sweeps": 1, "calibrate": False})

    def _op_ir(self) -> None:
        """有人按红外遥控器（固件 v4）：按住时遥控器约 110 ms 重发一次。"""
        key, end = self.rng.choice(IR_KEYS), time.monotonic() + self.rng.uniform(0.1, 1.5)
        while time.monotonic() < end:
            self._manual(0.3)  # 固件松手 0.3 s 后停
            self.app.world.ir_press(key)
            self._manual(0.3)
            time.sleep(0.11)

    def _op_wait(self) -> None:
        time.sleep(self.rng.uniform(3, 12))  # 发呆：让一轮自己跑到时间到 / 找到 / 没找到

    def _hold(self, motion: str, seconds: float, release: bool) -> None:
        end = time.monotonic() + seconds
        while True:
            self._manual(0)
            self.post("/api/hold", {"motion": motion})
            self._manual(0)
            if time.monotonic() >= end:
                break
            time.sleep(0.14)  # 网页按住时的心跳
        if release:
            self.post("/api/release")

    def _manual(self, extra: float) -> None:
        self.last_manual = max(self.last_manual, time.monotonic() + extra)

    # ---------- 故障 ----------
    def _faults(self) -> None:
        rng, link, cam = self.fault_rng, self.app.link, self.app.reader
        while not self.done.wait(rng.uniform(2, 6)):
            kind = rng.choice(list(FAULTS))
            self.report.faults[kind] += 1
            dur, now = rng.uniform(0.5, 4), time.monotonic()
            if kind == "loss":
                link.fail_p = rng.choice([0.05, 0.15, 0.3])
            elif kind == "delay":
                link.delay_s = rng.choice([0.05, 0.15, 0.3])
            elif kind == "down":
                link.down_until = now + dur
            else:
                cam.stall_until = now + dur
            self.done.wait(dur)
            link.fail_p, link.delay_s = 0.0, 0.0

    def _clear_faults(self) -> None:
        link = self.app.link
        link.fail_p, link.delay_s, link.down_until = 0.0, 0.0, 0.0
        self.app.reader.stall_until = 0.0

    # ---------- 监视 ----------
    def _monitor(self) -> None:
        app, runner = self.app, self.runner
        since: dict[str, float] = {}  # 某个可疑状态从什么时候开始（短暂的竞态不算，持续才算）
        rounds, next_status = runner.rounds, 0.0

        def lasting(key: str, now_bad: bool, grace: float) -> bool:
            if not now_bad:
                since.pop(key, None)
                return False
            return time.monotonic() - since.setdefault(key, time.monotonic()) > grace

        while not self.done.wait(0.05):
            now = time.monotonic()
            if now >= next_status:  # I2：和网页一样查状态（网页 0.3 s 一次）
                next_status = now + 0.2
                self._status()
            roams = sum(1 for t in threading.enumerate() if t.name == "roam" and t.is_alive())
            if roams > 1:
                self.bad(f"I4 同时有 {roams} 个找人偶线程")
            if lasting("calib+roam", runner.active and app.calibrating, 0.3):
                self.bad("I4 标定和找人偶同时在跑")
            sig, delay = app.actuator.last_signal, app.link.delay_s
            if sig not in LIGHTS:
                self.bad(f"I5 不认识的灯语 {sig!r}")
            if lasting("estop-light", app.ctl.estopped and sig != "stopped", 0.5 + 4 * delay):
                self.bad(f"I5 急停中灯是 {sig}，不是琥珀色")
            arrived_bad = sig == "arrived" and app.patrol.status()["phase"] != "ARRIVED"
            if lasting("arrived-light", arrived_bad, 0.5):
                self.bad("I5 没到达却亮着到达灯")
            if app.automation_active or runner.running:
                self.last_auto = now
            quiet = now - max(self.last_auto, self.last_manual) > QUIET_S + 3 * delay
            if quiet and self._moving():
                w = app.world
                still = f"{w.motion.name}·巡航 {w.cruise}"
                self.bad(f"I6 没人让车动 {QUIET_S} s 了，车还在动（{still}）")
                self.last_manual = now  # 同一次只记一条
            if runner.rounds != rounds:
                rounds = runner.rounds
                how = _ending(runner.last)
                self.report.endings[how] += 1
                if how.endswith("?"):
                    self.log(f"说不清的结束：{runner.last.get('reason')}；之前的操作 {self.recent}")
            if runner.error:
                self.bad(f"I8 找人偶出错：{runner.error}")

    def _status(self) -> None:
        t0 = time.monotonic()
        try:
            with self._opener.open(self.base + "/api/status", timeout=5) as r:
                json.loads(r.read())
        except (OSError, ValueError) as e:
            self.bad(f"I1 /api/status 没有回答（{type(e).__name__}: {e}）")
            return
        dt = time.monotonic() - t0
        self.report.status_max_s = max(self.report.status_max_s, dt)
        if dt > 1.0:
            self.bad(f"I2 /api/status 用了 {dt:.2f} s")

    def _final(self) -> None:
        """I7：恢复网络、解除急停、全部停止：几秒内一切归零，灯灭。"""
        app, runner = self.app, self.runner
        self.post("/api/reset")
        self.post("/api/stop_all", {"reason": "Soak end"})

        def settled() -> bool:
            return (
                not runner.running
                and app.auto_token is None
                and not app.automation_active
                and not self._moving()
                and app.actuator.last_signal == "off"
                and app.world.light == "off"
            )

        if not self._wait(settled, 8):
            w = app.world
            self.bad(
                f"I7 收尾 8 s 后还没归零：任务 {runner.running} · 令牌 {app.auto_token} · "
                f"自动 {app.automation_active} · 车 {w.motion.name}/巡航 {w.cruise} · "
                f"灯 {app.actuator.last_signal}/车上 {w.light}"
            )

    # ---------- 工具 ----------
    def post(self, path: str, body: dict | None = None, timeout: float = 5.0) -> tuple[int, dict]:
        data = json.dumps(body or {}).encode()
        req = urllib.request.Request(
            self.base + path, data=data, headers={"Content-Type": "application/json"}
        )
        try:
            with self._opener.open(req, timeout=timeout) as r:
                code, raw = r.status, r.read()
        except urllib.error.HTTPError as e:
            code, raw = e.code, e.read()
        except OSError as e:
            self.bad(f"I1 {path} {body} 没有回答（{type(e).__name__}: {e}）")
            return 0, {}
        try:
            reply = json.loads(raw or b"{}")
        except ValueError:
            reply = {"raw": raw[:80].decode(errors="replace")}
        err = str(reply.get("error", "")) if isinstance(reply, dict) else ""
        self.report.replies[f"{code} {err}".strip()] += 1
        if code != 200 and not (code == 409 and err in REFUSALS):
            self.bad(f"I1 {path} {body} → {code} {reply}")
        return code, reply if isinstance(reply, dict) else {}

    def _moving(self) -> bool:
        w = self.app.world
        w.step()  # 先把固件计时（脉冲结束、看门狗、巡航心跳）算到这一刻
        return w.motion != Motion.STOP or bool(w.cruise)

    @staticmethod
    def _wait(cond: Callable[[], bool], timeout: float) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return True
            time.sleep(0.02)
        return cond()

    def bad(self, msg: str) -> None:
        key = msg.split("：")[0][:40]
        if msg in self._seen_errors and msg.startswith("I8"):
            return  # 同一个出错只记一次
        self._seen_errors.add(msg)
        if len(self.report.violations) >= MAX_VIOLATIONS:
            self.report.more += 1
            return
        self.report.violations.append(f"{time.monotonic() - self.t0:6.1f}s {msg}")
        self.log(f"✗ {msg}") if key else None

    def _thread_died(self, args: threading.ExceptHookArgs) -> None:
        name = args.thread.name if args.thread else "?"
        self.bad(f"I8 线程 {name} 出错退出：{args.exc_type.__name__}: {args.exc_value}")


def _ending(last: dict) -> str:
    """这一轮怎么结束的（报告里按它数）。"""
    stage = last.get("stage", "?")
    reason = str(last.get("reason") or "")
    if last.get("result") == "ARRIVED":
        how = "到达"
    elif reason.startswith("stopped by the console: "):
        how = "控制台全停（" + reason.removeprefix("stopped by the console: ") + "）"
    elif "camera lost" in reason:
        how = "画面断了"
    elif reason == "time up":
        how = "时间到"
    else:
        how = str(last.get("result") or reason or "停")[:40] + " ?"
    return f"阶段{stage} {how}"


def run(
    seconds: float = 300.0, seed: int | None = None, log: Callable[[str], None] | None = print
) -> Report:
    """跑一次浸泡，返回报告（report.ok = 不变量全部成立）。"""
    return Soak(seconds, random.randrange(1_000_000) if seed is None else seed, log).run()
