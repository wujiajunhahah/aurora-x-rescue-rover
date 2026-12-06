"""找人偶：一个指令、三个阶段，路径一样，只差「怎么挪到下一个地方」。

stage 1 原地找：原地把所有方向扫全（巡检：舵机 4 个视点 × 车身每次转 90°），看到 → 对准 → 靠近 → 停。
stage 2 走着找：原地扫满一整圈 → 没有 → 转 leg_turn_deg → 直走 leg_m（摄像头边走边左右扫）→ 再扫一整圈 …
stage 3 避障找：固件避障巡航一直走，摄像头同时左右扫、一直识别；认出就停下对准靠近，没确认住就接着走（D-052）。
走的途中看到目标 → 停下交给巡检（扫、对准、靠近）。stage 0 = 只避障巡航不找（避障 / 架空测试用）。

只经控制台 HTTP 接口（console_client.api）说话，不知道终端、网页、记录文件：
终端（tools/find.py）在前台调 run()；网页控制台在后台线程跑同一个 Roam，status() 显示、stop() 停。
"""

# ruff: noqa: E501  中文注释和日志不拆行
from __future__ import annotations

import json
import threading
import time
import urllib.error
from dataclasses import dataclass, field
from pathlib import Path

from .console_client import api, frame_jpeg

DONE = ("ARRIVED", "LOCKED", "NOT_FOUND", "ABORTED")


class TakenOver(Exception):
    """控制台作废了这个任务的令牌：人工接管、按了停止、急停，或者别的自动任务开始了。"""


class RoamAbort(Exception):
    """这一轮没法接着跑（比如画面断了）：停车结束，灯琥珀色。"""


STAGES = {
    0: "cruise only",
    1: "search in place",
    2: "search while moving",
    3: "avoid obstacles + search",
}


@dataclass
class RoamConfig:
    stage: int = 1
    seconds: float = 300.0  # 一轮最多多久
    # stage 2/3 的路线：「扩展方形」（搜救常用）——每段之间右转 90°，段长 leg_m, leg_m, 2leg_m, 2leg_m … 到 area_m/2 封顶，
    # 之后绕着起点转圈：leg_m=0.75、area_m=3 时扫描点在起点和它四周 ±0.75 m 的四个角，3×3 m 里任何一点离某个扫描点都 ≤ 1.1 m
    leg_m: float = 0.75
    area_m: float = 3.0  # 搜索范围边长（以起点为中心）
    leg_turn_deg: float = 90.0
    forward_mps: float = 0.17  # 速度 75 约 0.17 m/s（粗测），把米换成秒
    speed: int = 75  # stage 3 / 0 固件巡航速度
    wall: int = 0  # stage 3 虚拟墙灵敏度（0 = 不贴胶带）
    rotate_deg_per_s: float = 213.0  # 真车标定的原地转速（config/patrol.json）
    sweep_views: tuple[int, ...] = ()  # 走的途中舵机来回扫的角度（空 = 正对前方）
    sweep_dwell_s: float = 0.6  # 走的途中每个视点停多久（约 4 帧）
    stall_change: float = 2.0  # stage 3：同一视点前后画面平均灰度差小于它 = 车被顶住了
    min_conf: float = 0.45  # 走的途中置信度至少这么高才算看到
    seen_frames: int = 2  # 走的途中 seen_window_s 秒内至少这么多「不同的帧」看到才停下（单帧误检不停）
    seen_window_s: float = 1.5
    ignore_after_miss_s: float = 5.0  # stage 3：停下没确认住、接着巡航后，这么久不理识别结果
    record: bool = True  # 每轮自动录像（控制台 /api/record）
    video_lost_s: float = 2.0  # 画面断了（控制台判断「断了」本身要 0~3 s）再过这么久：停车结束这一轮（看不见就别走）


@dataclass
class RoamResult:
    result: str | None = None  # ARRIVED / NOT_FOUND / ABORTED …；None = 没结束（时间到、被停）
    found_s: float | None = None  # 第一次看到目标是第几秒
    seconds: float = 0.0
    stations: int = 0  # 扫了几个地方（stage 1 = 1）
    turns: int = 0  # 换地方时转了几次
    handoffs: int = 0  # 走的途中看到目标、停下交给巡检几次
    avoid_requests: int = 0  # stage 3：画面不动 → 让固件避障几次
    frames: int = 0
    video: str | None = None
    stop_reason: str = ""
    failed: bool = False  # 自己结束、没到达（没找到 / 时间到 / 画面断了 / 出错，灯琥珀色）；避障巡航到点、被停、被接管不算
    events: list[str] = field(default_factory=list)


class Roam:
    def __init__(
        self,
        base: str,
        cfg: RoamConfig,
        frames_dir: Path | None = None,
        on_event=None,
        override0: int | None = None,
    ):
        self.base, self.cfg, self.frames_dir = base, cfg, frames_dir
        self.on_event = on_event or (lambda line: None)
        self.res = RoamResult()
        self.phase = "IDLE"
        self._halt = threading.Event()
        self._t0 = 0.0
        self._last_save = -1.0
        self.token: int | None = None  # 控制台发的自动任务令牌（旧控制台没有 = None）
        self.finished = False  # run() 进入收尾以后为 True
        self._override0 = override0  # 开始时控制台的全停计数：这一轮里它变了 = 控制台全停过
        self._lost_since: float | None = None  # 画面从什么时候断的

    # ---------- 给网页 / 终端 ----------
    def stop(self) -> None:
        self._halt.set()

    @property
    def active(self) -> bool:
        """在跑、没被叫停、还没进收尾。"""
        return not self.finished and not self._halt.is_set()

    def status(self) -> dict:
        r = self.res
        return {
            "stage": self.cfg.stage,
            "stage_name": STAGES.get(self.cfg.stage, "?"),
            "phase": self.phase,
            # 跑完了显示这一轮的总时长，不再往上数
            "t": (r.seconds or round(time.monotonic() - self._t0, 1)) if self._t0 else 0.0,
            "found_s": r.found_s,
            "stations": r.stations,
            "turns": r.turns,
            "handoffs": r.handoffs,
            "avoid_requests": r.avoid_requests,
            "result": r.result,
            "reason": r.stop_reason,
            "failed": r.failed,
            "video": r.video,
            "events": r.events[-12:],
        }

    # ---------- 主流程 ----------
    def run(self) -> RoamResult:
        r = self.res
        self._t0 = time.monotonic()
        if self.frames_dir:
            self.frames_dir.mkdir(parents=True, exist_ok=True)
        got = api(self.base, "/api/auto", {"action": "begin", "who": f"stage {self.cfg.stage}"})
        self.token = got.get("token") if isinstance(got, dict) else None
        if self._override0 is None:  # 网页上开始的：点开始那一刻已经记过（更早），用那个
            self._override0 = got.get("override") if isinstance(got, dict) else None
        if self.cfg.record:
            r.video = api(self.base, "/api/record", {"on": True}).get("file")
            self._log(f"recording {r.video}")
        self._log(f"stage {self.cfg.stage}: {STAGES.get(self.cfg.stage, '?')}")
        taken = False
        try:
            self._mission()
        except TakenOver:
            taken = True
        except RoamAbort as exc:
            r.failed = True
            r.stop_reason = str(exc)
            self._log(r.stop_reason)
        except Exception:
            r.failed = True
            raise
        finally:
            self.finished = True
            if taken or self._halt.is_set():
                # 控制台全停的（按了停止 / 人工接管 / 急停 / 断网 / 换模式）：先察觉令牌作废还是先察觉叫停
                # 看时机，原因统一问控制台，记录和网页才说得清为什么停
                why = self._console_reason()
                if why:
                    r.stop_reason = f"stopped by the console: {why}"
                elif taken:
                    r.stop_reason = r.stop_reason or "taken over (manual / stop / e-stop)"
            # 收尾指令也带令牌：令牌已作废（被接管 / 停止 / 急停）时控制台已经替它停过车，
            # 会忽略这几条，不会打断人的手动操作或新开的任务
            self._quiet("/api/patrol", {"action": "stop"})
            self._quiet("/api/cruise", {"action": "stop"})
            self._quiet("/api/release", {})
            if r.video:
                self._quiet("/api/record", {"on": False})
            if not taken and not self._halt.is_set() and r.result != "ARRIVED":
                # 自己结束的：避障巡航到点 → 灭；没找到 / 时间到 / 画面断了 / 出错 → 琥珀色 + 一声低音（算失败）。
                # 被接管 / 停止 / 急停的不管：控制台已经设好灯了
                r.failed = r.failed or self.cfg.stage != 0
                self._light("stopped" if r.failed else "off")
            self._quiet("/api/auto", {"action": "end"})
            r.seconds = round(time.monotonic() - self._t0, 1)
            self.phase = r.result or "STOPPED"
            self._log(f"done: {r.result or 'stopped'} {r.stop_reason}".rstrip())
        return r

    def _left(self) -> float:
        return self.cfg.seconds - (time.monotonic() - self._t0)

    def _mission(self) -> None:
        c, r = self.cfg, self.res
        if c.stage == 0:  # 只避障巡航（测试用）
            self._move(c.seconds, seek=False)
            r.stop_reason = r.stop_reason or ("stopped" if self._halt.is_set() else "time up")
            return
        if c.stage == 1:  # 原地一直扫，直到到达
            r.stations = 1
            self._finish(self._patrol(sweeps=0))
            return
        if c.stage == 3:
            self._cruise_and_search()
            return
        legs = square_spiral(c.leg_m, c.area_m / 2)
        first = True
        while not self._halt.is_set() and self._left() > 0:
            r.stations += 1
            p = self._patrol(sweeps=1)  # 这个地方：所有方向扫满一圈
            if p.get("phase") in ("ARRIVED", "LOCKED", "ABORTED") or self._halt.is_set():
                self._finish(p)
                return
            if not first:  # 第一段沿着车头直走，之后每段先转 leg_turn_deg
                self._turn(c.leg_turn_deg)
            first = False
            self._move(next(legs) / c.forward_mps, seek=True)  # 看到目标会提前停下，回到上面扫
        r.stop_reason = r.stop_reason or ("stopped" if self._halt.is_set() else "time up")

    def _cruise_and_search(self) -> None:
        """stage 3：避障巡航和识别同时跑（D-052）。固件一直走、自己避障；摄像头左右扫、一直识别；
        两帧认出就停车，原地确认 → 对准 → 靠近；没确认住（误报 / 跟丢）就接着巡航，
        头 ignore_after_miss_s 秒不理识别结果，免得刚走又被同一个误报叫停。"""
        c, r = self.cfg, self.res
        ignore = 0.0
        while not self._halt.is_set() and self._left() > 0:
            if not self._move(self._left(), seek=True, ignore_s=ignore):
                break
            r.stations += 1
            p = self._patrol(sweeps=1)
            if p.get("phase") in ("ARRIVED", "LOCKED", "ABORTED") or self._halt.is_set():
                self._finish(p)
                return
            self._log(f"not confirmed here ({p.get('message', '')}) -> cruise on")
            ignore = c.ignore_after_miss_s
        r.stop_reason = r.stop_reason or ("stopped" if self._halt.is_set() else "time up")

    def _finish(self, p: dict) -> None:
        self.res.result = p.get("phase") if p.get("phase") in DONE else None
        self.res.stop_reason = p.get("message", "")

    # ---------- 原地扫（巡检）----------
    def _patrol(self, sweeps: int) -> dict:
        """开巡检：sweeps=1 扫满一整圈没找到就结束（NOT_FOUND）；0 = 一直扫到到达 / 停止 / 时间到。"""
        r = self._req("/api/patrol", {"action": "start", "calibrate": False, "sweeps": sweeps})
        if not r.get("ok"):
            if self._halt.is_set():  # 刚被控制台叫停（急停 / 停止）：收尾时问控制台原因
                return {}
            raise RoamAbort(f"console refused the patrol: {r.get('error', '?')}")
        last, p = "", {}
        while not self._halt.is_set() and self._left() > 0:
            time.sleep(0.4)
            st = self._status()
            self._check_video(st)
            p = st["patrol"]
            self.phase = p["phase"]
            if p["phase"] in ("CONFIRM", "ALIGN", "APPROACH") and self.res.found_s is None:
                self.res.found_s = round(time.monotonic() - self._t0, 1)
            msg = f"{p['phase']}: {p['message']}"
            if msg != last:
                self._log(f"  {msg}")
                last = msg
            if p["phase"] in DONE:
                break
        self._quiet("/api/patrol", {"action": "stop"})
        return p

    # ---------- 换地方 ----------
    def _move(self, seconds: float, seek: bool, ignore_s: float = 0.0) -> bool:
        """走 seconds 秒：stage 2 直走（连续前进脉冲），stage 3 / 0 固件避障巡航；摄像头左右扫。
        seek 时看到目标就停，返回 True。"""
        c, r = self.cfg, self.res
        cruise = c.stage in (0, 3)
        self.phase = "CRUISE" if cruise else "MOVE"
        self._light("search")  # 巡航 / 走着找：蓝色呼吸
        if cruise:
            got = self._req("/api/cruise", {"action": "start", "speed": c.speed, "wall": c.wall})
            if not got.get("ok"):
                if self._halt.is_set():  # 刚被控制台叫停（急停 / 停止）：收尾时问控制台原因
                    return False
                raise RoamAbort(f"console refused the cruise: {got.get('error', '?')}")
        self._log(
            f"{'cruise (firmware avoids obstacles)' if cruise else 'drive straight'} ~{seconds * c.forward_mps:.1f} m, camera sweeping"
        )
        views = list(c.sweep_views) or [None]
        vi, last_at, still = 0, {}, 0
        hits: list[float] = []  # 看到目标的时刻（每个检测帧只算一次）
        last_frame = None
        self._servo(views[0])
        t_end = time.monotonic() + max(0.0, min(seconds, self._left()))
        seek_from = time.monotonic() + ignore_s  # 这之前看到的不算（刚放过一个误报）
        view_until, pulse_until = time.monotonic() + c.sweep_dwell_s, 0.0
        try:
            while not self._halt.is_set():
                now = time.monotonic()
                if now >= t_end:
                    return False
                if (
                    not cruise and now >= pulse_until
                ):  # 直走：一个脉冲做完再发下一个（单个 ≤ 1000 ms）
                    ms = int(min(800, (t_end - now) * 1000))
                    if ms >= 60:
                        self._req("/api/pulse", {"motion": "forward", "ms": ms})
                        pulse_until = now + ms / 1000 + 0.05
                time.sleep(0.15)
                now = time.monotonic()
                st = self._status()
                if st["control"]["estopped"] or (cruise and not st["control"].get("cruise")):
                    r.stop_reason = "stopped by the console (e-stop / WiFi lost)"
                    self._log(r.stop_reason)
                    self._halt.set()
                    return False
                self._check_video(st)
                self._save_frame()
                if now >= view_until:  # 摄像头扫到下一个视点；巡航时顺便看车是不是被顶住了
                    if cruise and (st["stream"].get("frame_age") or 9) < 0.5:
                        cur = _small(self._frame())
                        prev = last_at.get(vi)
                        still = (
                            still + 1
                            if cur is not None
                            and prev is not None
                            and abs(cur - prev).mean() < c.stall_change
                            else 0
                        )
                        last_at[vi] = cur
                        if still >= 2:  # 两个视点都和上一圈一样：车没在走（超声波测不到的东西挡着）
                            self._req("/api/cruise", {"action": "avoid"})
                            r.avoid_requests += 1
                            self._log("picture unchanged at 2 views -> asked the firmware to avoid")
                            still, last_at = 0, {}
                    vi = (vi + 1) % len(views)
                    self._servo(views[vi])
                    view_until = now + c.sweep_dwell_s
                det = st["detector"]
                dets = [x for x in det.get("detections", []) if x.get("conf", 0) >= c.min_conf]
                if seek and dets and now >= seek_from and det.get("processed") != last_frame:  # 同一帧只算一次
                    last_frame = det.get("processed")
                    hits = [t for t in hits if now - t < c.seen_window_s] + [now]
                    if len(hits) >= c.seen_frames:
                        best = max(dets, key=lambda x: x["conf"])
                        r.found_s = r.found_s or round(now - self._t0, 1)
                        r.handoffs += 1
                        self._log(f"target seen while moving ({len(hits)} frames, conf {best['conf']:.2f}) -> stop and scan here")
                        return True
            return False
        finally:
            self._quiet(*(("/api/cruise", {"action": "stop"}) if cruise else ("/api/release", {})))

    def _turn(self, deg: float) -> None:
        """原地转 deg（正 = 右），按标定转速换成脉冲。"""
        c = self.cfg
        self.phase = "TURN"
        total = round(abs(deg) / c.rotate_deg_per_s * 1000)
        motion = "rotate_right" if deg > 0 else "rotate_left"
        for ms in chunks(total, 900):  # 控制台单个脉冲最多 1000 ms
            self._req("/api/pulse", {"motion": motion, "ms": ms})
            time.sleep(ms / 1000 + 0.15)
        time.sleep(0.4)
        self.res.turns += 1
        self._log(f"turned {deg:+.0f} deg ({total} ms) to the next spot")

    # ---------- 小工具 ----------
    def _servo(self, angle: int | None) -> None:
        if angle is not None:
            self._req("/api/servo", {"angle": angle})

    def _req(self, path: str, body: dict) -> dict:
        """自动任务发给控制台的指令：带上令牌；令牌被作废（人工接管 / 停止 / 急停）就整轮停下。"""
        if self.token is not None:
            body = {**body, "token": self.token}
        try:
            r = api(self.base, path, body)
        except urllib.error.HTTPError as e:  # 控制台拒绝（409 等）：读出原因，别让这一轮带着英文报错崩掉
            r = _error_body(e)
        if isinstance(r, dict) and r.get("error") == "taken over":
            raise TakenOver()
        return r

    def _check_video(self, st: dict) -> None:
        """画面断了 video_lost_s 秒：看不见就别走，停车结束这一轮。"""
        now = time.monotonic()
        if st.get("stream", {}).get("connected", True):
            self._lost_since = None
        elif self._lost_since is None:
            self._lost_since = now
        elif now - self._lost_since >= self.cfg.video_lost_s:
            raise RoamAbort(f"camera lost for {self.cfg.video_lost_s:.0f} s")

    def _status(self) -> dict:
        st = api(self.base, "/api/status")
        auto = st.get("auto")
        if self.token is not None and auto is not None and auto.get("token") != self.token:
            raise TakenOver()  # 别人接管了：不等下一条指令被拒，马上停
        return st

    def _console_reason(self) -> str | None:
        """这一轮里控制台全停过（按了停止 / 人工接管 / 急停 / 指令发不到小车 / 换模式）就返回它记的原因。
        没全停过（终端 Ctrl-C、别的任务接管）或旧控制台没有计数：None，别拿上一次的原因冒充。"""
        if self._override0 is None:
            return None
        try:
            auto = api(self.base, "/api/status").get("auto") or {}
        except (OSError, ValueError):
            return None
        if auto.get("override", 0) <= self._override0:
            return None
        return auto.get("reason") or None

    def _light(self, pattern: str) -> None:
        self._quiet("/api/signal", {"pattern": pattern})

    def _quiet(self, path: str, body: dict) -> None:
        """不在乎结果的指令（灯、收尾）：带令牌发，出错 / 被接管都不管。"""
        try:
            self._req(path, body)
        except (OSError, TakenOver):
            pass

    def _save_frame(self) -> None:
        if not self.frames_dir:
            return
        t = time.monotonic() - self._t0
        if t - self._last_save < 0.5:
            return
        jpeg = self._frame()
        if jpeg is None:
            return
        self.res.frames += 1
        (self.frames_dir / f"{self.res.frames:04d}_{t:05.1f}s.jpg").write_bytes(jpeg)
        self._last_save = t

    def _frame(self) -> bytes | None:
        """当前画面；还没有画面（控制台 503）或一时取不到就返回 None，不让这一轮崩掉。"""
        try:
            return frame_jpeg(self.base)
        except OSError:
            return None

    def _log(self, msg: str) -> None:
        line = f"{time.monotonic() - self._t0:6.1f}s {msg}"
        self.res.events.append(line)
        self.on_event(line)


def square_spiral(unit: float, cap: float):
    """扩展方形的段长：unit, unit, 2unit, 2unit, 3unit … 每段不超过 cap（到了就一直是 cap，绕着起点转圈）。"""
    n = 1
    while True:
        leg = min(n * unit, cap) if cap > 0 else n * unit
        yield leg
        yield leg
        n += 1


def chunks(total_ms: int, most: int) -> list[int]:
    """把 total_ms 拆成每段不超过 most 的整数毫秒，和等于 total_ms（≤ 0 → 空）。
    （原来用浮点余数循环：633.8 ms 发完 633 剩 0.8，int 成 0 就死循环。）"""
    n = -(-max(total_ms, 0) // most)
    return [total_ms // n + (1 if i < total_ms % n else 0) for i in range(n)] if n else []


def _error_body(e: urllib.error.HTTPError) -> dict:
    try:
        r = json.loads(e.read())
    except (ValueError, OSError):
        r = None
    return r if isinstance(r, dict) else {"ok": False, "error": f"HTTP {e.code}"}


def _small(jpeg: bytes):
    import cv2
    import numpy as np

    g = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE) if jpeg else None
    if g is None:  # 取画面失败（WiFi 卡了）：这次不判断车有没有被顶住，别让整轮崩掉
        return None
    return cv2.resize(g, (32, 24), interpolation=cv2.INTER_AREA).astype("float32")
