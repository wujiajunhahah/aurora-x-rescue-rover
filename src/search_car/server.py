"""手机/电脑控制台的后端：只用标准库的 HTTP 服务。

    python -m search_car.server --mock                 # 没有小车，用模拟器调界面
    python -m search_car.server --camera-ip 192.168.4.1  # 真实小车（电脑已连摄像头热点）

电脑同时是视频分发者和安全层：浏览器 → 本服务 → 摄像头。手机停止心跳、断网、切后台，
本服务都会在 ttl 内发停车指令（官方固件自己没有超时停车）。
"""

from __future__ import annotations

import argparse
import json
import socket
import threading
import time
from dataclasses import asdict
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from .calibrate import Calibrator
from .camera import FLIPS, FrameHub, MjpegReader, Recorder, save_snapshot
from .link import MotionController, WsLink
from .mock import MockCamera, MockLink, MockWorld
from .patrol import Patrol, PatrolConfig, viewpoints_around
from .protocol import (
    CAMERA_IP,
    Light,
    Motion,
    encode_arrival,
    encode_avoid_now,
    encode_estop_distance,
    encode_light,
    encode_sound,
    encode_wall,
    encode_watchdog,
)
from .runlog import RunLogger
from .targets import get_target, load_targets
from .vision import DetectionWorker, MockDetector, build_detector

ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = ROOT / "web"
CAPTURES = ROOT / "captures"

MOTIONS = {
    "forward": Motion.FORWARD,
    "backward": Motion.BACKWARD,
    "left": Motion.STRAFE_LEFT,
    "right": Motion.STRAFE_RIGHT,
    "rotate_left": Motion.ROTATE_LEFT,
    "rotate_right": Motion.ROTATE_RIGHT,
}


def route_warning(ip: str) -> str:
    """发往小车的流量如果走了 utun（代理软件的 TUN），指令会延迟、超时，停车可能晚到几秒。"""
    import subprocess

    try:
        out = subprocess.run(
            ["route", "-n", "get", ip], capture_output=True, text=True, timeout=2
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    iface = next((ln.split(":", 1)[1].strip() for ln in out.splitlines() if "interface:" in ln), "")
    if iface.startswith("utun"):
        return (
            f"Traffic to the car goes through {iface} (proxy TUN). Quit FlClash/VPN before driving."
        )
    return ""


def save_patrol_calibration(result: dict, path: Path = ROOT / "config" / "patrol.json") -> None:
    """把标定结果合并进 config/patrol.json（下次启动直接用）。"""
    try:
        cfg = json.loads(path.read_text(encoding="utf8"))
    except (OSError, ValueError):
        cfg = {}
    cfg.update(result)
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf8")


def load_camera_flip(path: Path = ROOT / "config" / "camera.json") -> str:
    """摄像头装反时的画面翻转设置（none / rot180 / vflip / hflip）。"""
    try:
        flip = json.loads(path.read_text(encoding="utf8")).get("flip", "none")
    except (OSError, ValueError):
        return "none"
    return flip if flip in FLIPS else "none"


def load_patrol_config(
    target: str = "person", path: Path | None = ROOT / "config" / "patrol.json"
) -> PatrolConfig:
    """默认值 → 目标的靠近参数（config/targets.json）→ 标定结果（config/patrol.json）。"""
    cfg = PatrolConfig(**get_target(target).patrol)
    data = {}
    if path is not None and path.exists():
        data = json.loads(path.read_text())
        for k, v in data.items():
            if hasattr(cfg, k):
                setattr(cfg, k, tuple(v) if isinstance(v, list) else v)
    if "viewpoints" not in data:  # 扫描视点跟着舵机中心走
        cfg.viewpoints = viewpoints_around(cfg.servo_center)
    if "rotate_sign" in data:  # 转向已经在真车上实测过：发现目标后不用再小转自检
        cfg.probe_direction = False
    return cfg


class ControllerActuator:
    """把巡检的动作请求接到运动控制器上（急停、心跳、日志都复用同一套）。"""

    def __init__(self, ctl: MotionController, drive: bool = True):
        self.ctl, self.drive = ctl, drive  # drive=False：拒绝一切车轮动作（第二道保险）
        self.last_signal = "off"

    def set_servo(self, angle: int) -> None:
        self.ctl.set_servo(angle)

    def rotate(self, direction: int, ms: int) -> bool:
        if not self.drive:
            return False
        motion = Motion.ROTATE_RIGHT if direction > 0 else Motion.ROTATE_LEFT
        return self.ctl.pulse(motion, ms)

    def forward(self, ms: int) -> bool:
        if not self.drive:
            return False
        return self.ctl.pulse(Motion.FORWARD, ms)

    def stop(self) -> None:
        self.ctl.release()

    def busy(self) -> bool:
        """上一个脉冲是否还没做完（按实际发出时刻计时），巡检据此给分段转动排队。"""
        return self.ctl.busy

    def signal(self, pattern: str) -> None:
        self.last_signal = pattern
        self.ctl.command(encode_light(Light[pattern.upper()]))

    def arm_arrival(self, cm: int) -> None:
        self.ctl.command(encode_arrival(cm))


class App:
    def __init__(
        self,
        camera_ip: str,
        mock: bool,
        detector: str = "auto",
        sound: bool = False,
        target: str = "person",
        drive: bool = True,
        flip: str = "none",
        log_runs: bool | None = None,
    ):
        self.mock, self.camera_ip, self.drive = mock, camera_ip, drive
        self.calib_heading = False  # 标定时前进测车头方向：真车上不可靠（D-019），默认不做
        self.net_warning = "" if mock else route_warning(camera_ip)
        self.hub = FrameHub()
        self.world: MockWorld | None = None
        if mock:
            self.world = MockWorld()
            self.link = MockLink(self.world)
            self.reader = MockCamera(self.hub, self.world)
        else:
            self.link = WsLink(f"ws://{camera_ip}:2080/ws")
            self.reader = MjpegReader(f"http://{camera_ip}:81/stream", self.hub, flip)
        # 固件 v2 的看门狗与超声波急停；官方固件会忽略这两条
        self.muted = not sound  # 默认静音，启动时加 --sound 才响
        self.ctl = MotionController(self.link, firmware_config=self._firmware_config())
        self.recorder = Recorder(self.hub, CAPTURES / "recordings")
        self.target = target
        # 模拟器是另一辆「车」：不用真车的标定文件
        self.patrol_cfg = load_patrol_config(
            target, None if mock else ROOT / "config" / "patrol.json"
        )
        self.patrol_cfg.drive = drive
        self.patrol_cfg.keep_searching = True  # 演示：没找到就一直找，直到按停止
        self.actuator = ControllerActuator(self.ctl, drive)
        self.patrol = Patrol(self.actuator, self.patrol_cfg, log=self.ctl._note)
        self.detector_kind = "mock" if mock and detector == "auto" else detector
        if self.detector_kind == "auto":
            self.detector_kind = "yolo"
        self.worker: DetectionWorker | None = None
        if self.detector_kind != "none":
            if self.detector_kind == "mock":
                make = lambda: MockDetector(self.world)  # noqa: E731
            else:
                make = lambda: build_detector(get_target(target).detector)  # noqa: E731
            self.worker = DetectionWorker(self.hub, make, self.patrol.on_frame)
        self._halt = threading.Event()
        self.started = time.time()
        # 自动标定：第一次开始巡检时先测舵机和转向，结果立即生效并写入 config/patrol.json
        self.calib = {"state": "never", "step": "", "error": "", "result": {}, "then_patrol": False}
        self._calib_cancel = threading.Event()
        # 运行记录：真车默认开（模拟器加 --log 才开），每次启动一个文件夹 captures/runs/<时间>/
        self.runlog: RunLogger | None = None
        if (not mock) if log_runs is None else log_runs:
            self.runlog = RunLogger(
                CAPTURES / "runs",
                {
                    "mock": mock,
                    "camera_ip": camera_ip,
                    "target": target,
                    "drive": drive,
                    "flip": flip,
                    "patrol_config": asdict(self.patrol_cfg),
                },
                repo=ROOT,
            )
            self.ctl.on_note = lambda msg: self.runlog.event("log", msg=msg)
        self._run_id, self._run_open, self._last_snap = None, False, 0.0

    def start(self) -> None:
        self.reader.start()
        self.ctl.set_servo(self.patrol_cfg.servo_center)  # 开机先把摄像头摆正
        self.ctl.start()
        if self.worker:
            self.worker.start()
        threading.Thread(target=self._patrol_loop, name="patrol", daemon=True).start()

    def close(self) -> None:
        self._halt.set()
        self.patrol.stop("Server stopping")
        self._record()
        self.recorder.stop()
        if self.worker:
            self.worker.close()
        self.ctl.close()
        if self.runlog:
            self.runlog.close()
        self.reader.close()

    def _patrol_loop(self) -> None:
        while not self._halt.wait(0.05):
            try:
                if self.ctl.estopped and self.patrol.active:
                    self.patrol.stop("Emergency stop")
                if self.ctl.fail_streak >= 3 and self.ctl.cruise_speed:
                    self.ctl.release()
                    self.ctl._note("cruise stopped: commands are not reaching the car")
                if self.ctl.fail_streak >= 3 and (self.patrol.active or self.calibrating):
                    self.cancel_calibration()
                    self.patrol.stop("Commands are not reaching the car (WiFi lost?)")
                self.patrol.step(time.monotonic())
                self._record()
            except Exception as exc:  # noqa: BLE001  巡检出错时停车，不能让线程静默退出
                self.ctl.release()
                self.ctl._note(f"patrol error: {exc}")

    def _record(self) -> None:
        """运行记录：每次巡检开始/结束各记一条，进行中每 0.5 s 记一次状态快照。

        用巡检的开始时间区分每一次（停止后立刻又开始，中间那一瞬可能看不到「不在运行」）。
        """
        if not self.runlog:
            return
        p, now = self.patrol, time.monotonic()
        if p.started_at is not None and p.started_at != self._run_id:
            if self._run_open:
                self._end_run()  # 上一次结束得太快没看到：先补上结束记录
            self._run_id, self._run_open = p.started_at, True
            self.runlog.event("run_start", target=self.target, config=asdict(self.patrol_cfg))
        if (p.active or self.calibrating) and now - self._last_snap >= 0.5:
            self._last_snap = now
            st = p.status()
            self.runlog.event(
                "state",
                phase=st["phase"],
                message=st["message"],
                servo=st["servo"],
                heading=st["heading_est"],
                target_rel=st["target_rel"],
                det=st["detection"],
                size=st["approach"]["size"],
                calibrating=self.calibrating,
                link_ok=self.link.ok,
                latency_ms=self.link.latency_ms and round(self.link.latency_ms),
                fail_streak=self.ctl.fail_streak,
                fps=round(self.hub.fps, 1),
                frame_age=self.hub.age(),
                det_ms=self.worker.ms if self.worker else None,
            )
        if self._run_open and not p.active:
            self._end_run()

    def _end_run(self) -> None:
        p = self.patrol
        summary = {
            "result": p.s.result,
            "message": p.s.message,
            "elapsed_s": p._elapsed(),
            "events": list(p.events),
            "selfcal": {
                "rot_sign": p.rot_sign,
                "pan_sign": p.pan_sign,
                "turn_rate_deg_s": round(p.turn.rate, 1),
                "turn_coast_deg": round(p.turn.coast, 1),
            },
            "calibration": self.calib,
            "config": asdict(self.patrol_cfg),
        }
        self.runlog.event("run_end", **{k: summary[k] for k in ("result", "message", "elapsed_s")})
        self.runlog.run_summary(summary)
        self._run_open = False

    def _firmware_config(self) -> tuple[str, ...]:
        """固件 v2 配置：看门狗、急停距离、声音开关（官方固件会忽略）；每 5 s 重发一次。"""
        return (encode_watchdog(600), encode_estop_distance(15), encode_sound(not self.muted))

    def set_muted(self, muted: bool) -> None:
        self.muted = muted
        self.ctl.firmware_config = self._firmware_config()
        self.ctl.command(encode_sound(not muted))

    @property
    def calibrating(self) -> bool:
        return self.calib["state"] == "running"

    def calibrate(self, then_patrol: bool = False) -> bool:
        """后台标定：舵机（视场角、方向）→ 车身（转速、转向）。

        失败的项保留原值，巡检照样能跑（会自检）。
        """
        if self.calibrating:
            return False
        self._calib_cancel.clear()
        self.ctl.fail_streak = 0  # 重新开始：之前断网的失败计数不算
        self.calib = {
            "state": "running",
            "step": "camera servo",
            "error": "",
            "result": {},
            "then_patrol": then_patrol,
        }
        threading.Thread(target=self._run_calibration, name="calibrate", daemon=True).start()
        return True

    def set_servo_center(self, angle: int, save: bool = True) -> None:
        """摄像头正对车头的舵机角度：扫描视点跟着重排，立即生效。"""
        self.patrol_cfg.servo_center = angle
        self.patrol_cfg.viewpoints = viewpoints_around(angle)
        self.ctl.set_servo(angle)
        self.ctl._note(f"servo center set to {angle}")
        if save and not self.mock:
            save_patrol_calibration({"servo_center": angle})

    def cancel_calibration(self) -> None:
        self._calib_cancel.set()

    def _run_calibration(self) -> None:
        cfg = self.patrol_cfg
        rep = Calibrator(
            self.hub,
            self.ctl,
            log=self.ctl._note,
            aborted=lambda: self._calib_cancel.is_set() or self.ctl.estopped,
            on_step=lambda name: self.calib.update(step=name),
        ).run(
            cfg.hfov_deg,
            cfg.pan_sign,
            cfg.servo_center,
            drive=self.drive,
            heading=self.calib_heading,
        )
        if "servo_center" in rep.result:
            self.set_servo_center(rep.result["servo_center"], save=False)
        for k, v in rep.result.items():
            setattr(cfg, k, v)
        if rep.result and not self.mock:  # 模拟器测出的是模拟世界的值，不能写进真车配置
            save_patrol_calibration(rep.result)
        if rep.cancelled:
            state = "cancelled"
        elif rep.not_moving or (rep.errors and not rep.result):
            state = "failed"
        else:
            state = "partial" if rep.errors else "done"
        self.calib.update(state=state, step="", error="; ".join(rep.errors), result=rep.result)
        self.ctl._note(f"calibration {state}: {rep.result} {self.calib['error']}")
        if self.runlog:
            self.runlog.event("calibration", **self.calib)
        if not self.calib["then_patrol"] or rep.cancelled:
            return
        if rep.not_moving:  # 车身不动还去巡检，只会原地一直扫同一个方向
            self.ctl._note("patrol not started: the car did not move during calibration")
            self.calib.update(state="never", blocked=True)  # 放下车轮再点 Start 会重新标定
        else:
            self.patrol.start(time.monotonic())

    def manual_override(self) -> None:
        """人工接管：巡检中 → 中止巡检；到达后 → 解除固件对前进的锁定。"""
        self.cancel_calibration()
        if self.patrol.active:
            self.patrol.stop("Manual override")
        elif self.patrol.armed:
            self.patrol.release_arrival()

    def status(self) -> dict:
        telemetry = self.world.telemetry() if self.world else None
        return {
            "mock": self.mock,
            "target": self.target,
            "drive": self.drive,
            "camera_ip": self.camera_ip,
            "net_warning": self.net_warning,
            "calibration": self.calib,
            "config_ok": self.ctl.config_ok,
            "uptime": round(time.time() - self.started),
            "stream": {
                "connected": bool(self.reader.connected) and (self.hub.age() or 99) < 3,
                "fps": round(self.hub.fps, 1),
                "frame_age": self.hub.age(),
                "error": self.reader.error,
            },
            "link": {
                "ok": self.link.ok,
                "latency_ms": None if self.link.latency_ms is None else round(self.link.latency_ms),
                "error": self.link.last_error,
            },
            "control": self.ctl.snapshot(),
            "recording": {
                "active": self.recorder.active,
                "seconds": self.recorder.seconds(),
                "frames": self.recorder.frames,
            },
            # 小车目前不回传传感器数据（官方固件没有）；真机下为 null，界面显示「无数据」
            "telemetry": telemetry,
            "patrol": self.patrol.status(),
            "signal": {"last": self.actuator.last_signal, "muted": self.muted},
            "patrol_config": {
                k: getattr(self.patrol_cfg, k)
                for k in (
                    "hfov_deg",
                    "pan_sign",
                    "servo_center",
                    "rotate_deg_per_s",
                    "rotate_sign",
                    "detect_prob",
                )
            },
            "detector": self.worker.snapshot() if self.worker else {"state": "off"},
            "log": [{"t": t, "msg": m} for t, m in self.ctl.log[-12:]],
            "run_dir": str(self.runlog.dir.relative_to(ROOT)) if self.runlog else None,
        }


class Handler(SimpleHTTPRequestHandler):
    app: App

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    def log_message(self, fmt, *args):  # 安静一点：只打印错误
        if args and str(args[1]) not in ("200", "204", "304"):
            super().log_message(fmt, *args)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    # ---- GET ----
    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/status":
            return self._json(self.app.status())
        if path == "/api/stream":
            return self._stream()
        if path == "/api/log":  # 最近 400 条指令/巡检日志（完整记录在 captures/runs/）
            return self._json([{"t": t, "msg": m} for t, m in self.app.ctl.log])
        if path == "/api/frame.jpg":
            jpeg = self.app.hub.jpeg
            if not jpeg:
                return self._json({"error": "no frame"}, 503)
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(jpeg)))
            self.end_headers()
            self.wfile.write(jpeg)
            return None
        return super().do_GET()

    # ---- POST ----
    def do_POST(self):
        path = urlparse(self.path).path
        body = self._body()
        ctl = self.app.ctl
        if path in ("/api/hold", "/api/pulse", "/api/cruise") and not self.app.drive:
            return self._json({"ok": False, "error": "driving disabled (--no-drive)"}, 403)
        if path == "/api/hold":
            motion = MOTIONS.get(body.get("motion", ""))
            if motion is None:
                return self._json({"error": "unknown motion"}, 400)
            self.app.manual_override()
            return self._json({"ok": ctl.hold(motion)})
        if path == "/api/release":
            return self._json({"ok": ctl.release()})
        if path == "/api/pulse":
            motion = MOTIONS.get(body.get("motion", ""))
            if motion is None:
                return self._json({"error": "unknown motion"}, 400)
            self.app.manual_override()
            return self._json({"ok": ctl.pulse(motion, int(body.get("ms", 200)))})
        if path == "/api/patrol":
            if body.get("action") == "start":
                if ctl.estopped:
                    return self._json({"ok": False, "error": "emergency stop is active"}, 409)
                self.app.net_warning = "" if self.app.mock else route_warning(self.app.camera_ip)
                if self.app.net_warning:
                    return self._json({"ok": False, "error": self.app.net_warning}, 409)
                if self.app.worker is None or self.app.worker.state != "ready":
                    return self._json({"ok": False, "error": "detector not ready"}, 409)
                ctl.release()
                ctl.fail_streak = 0
                # 这次运行还没标定过：先自动标定，标定完自动开始巡检（calibrate=false 跳过）
                if body.get("calibrate", True) and self.app.calib["state"] == "never":
                    return self._json(
                        {"ok": self.app.calibrate(then_patrol=True), "calibrating": True}
                    )
                self.app.patrol.start(time.monotonic())
                return self._json({"ok": True})
            self.app.cancel_calibration()
            self.app.patrol.stop("Stopped by user", by_user=True)
            return self._json({"ok": True})
        if path == "/api/cruise":  # 固件 v3 避障巡航（方案 D）：start / stop / avoid
            action = body.get("action")
            if action == "start":
                if ctl.estopped:
                    return self._json({"ok": False, "error": "emergency stop is active"}, 409)
                if self.app.patrol.active or self.app.calibrating:
                    return self._json({"ok": False, "error": "stop the patrol first"}, 409)
                if "wall" in body:
                    ctl.command(encode_wall(int(body["wall"])))
                return self._json({"ok": ctl.cruise(int(body.get("speed", 75)))})
            if action == "avoid":
                ctl.command(encode_avoid_now())
                return self._json({"ok": True})
            return self._json({"ok": ctl.release()})
        if path == "/api/servo_center":  # 当前角度设为「摄像头正对车头」，立即生效并保存
            angle = max(35, min(145, int(body.get("angle", ctl.servo_angle))))
            self.app.set_servo_center(angle)
            return self._json({"ok": True, "servo_center": angle})
        if path == "/api/calibrate":
            if ctl.estopped:
                return self._json({"ok": False, "error": "emergency stop is active"}, 409)
            if self.app.patrol.active:
                return self._json({"ok": False, "error": "stop the patrol first"}, 409)
            return self._json({"ok": self.app.calibrate(then_patrol=False)})
        if path == "/api/signal":
            pattern = str(body.get("pattern", "off")).lower()
            if pattern.upper() not in Light.__members__:
                return self._json({"error": "unknown pattern"}, 400)
            self.app.actuator.signal(pattern)
            return self._json({"ok": True, "pattern": pattern})
        if path == "/api/sound":
            self.app.set_muted(not bool(body.get("on", True)))
            return self._json({"ok": True, "muted": self.app.muted})
        if path == "/api/estop":
            ctl.estop()
            return self._json({"ok": True, "estopped": True})
        if path == "/api/reset":
            ctl.reset()
            return self._json({"ok": True, "estopped": False})
        if path == "/api/servo":
            self.app.manual_override()  # 巡检中手动转摄像头 = 人工接管
            return self._json({"ok": True, "angle": ctl.set_servo(int(body.get("angle", 90)))})
        if path == "/api/snapshot":
            jpeg = self.app.hub.jpeg
            if not jpeg:
                return self._json({"error": "no frame"}, 503)
            saved = save_snapshot(jpeg, CAPTURES / "snapshots")
            return self._json({"ok": True, "file": saved.name})
        if path == "/api/record":
            if body.get("on"):
                return self._json({"ok": True, "file": self.app.recorder.start().name})
            saved = self.app.recorder.stop()
            return self._json({"ok": True, "file": saved.name if saved else None})
        return self._json({"error": "not found"}, 404)

    # ---- 工具 ----
    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except json.JSONDecodeError:
            return {}

    def _json(self, obj: dict, code: int = 200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.end_headers()
        seq = 0
        try:
            while True:
                jpeg, seq2 = self.app.hub.wait_new(seq)
                if jpeg is None or seq2 == seq:
                    continue
                seq = seq2
                self.wfile.write(
                    b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                    + str(len(jpeg)).encode()
                    + b"\r\n\r\n"
                    + jpeg
                    + b"\r\n"
                )
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return


def lan_addresses() -> list[str]:
    addrs = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addrs.add(info[4][0])
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.4.1", 9))  # 不会真的发包，只用来选出走小车热点的那块网卡
            addrs.add(s.getsockname()[0])
    except OSError:
        pass
    return sorted(a for a in addrs if not a.startswith("127."))


def main() -> None:
    ap = argparse.ArgumentParser(description="手机/电脑控制台后端")
    ap.add_argument("--mock", action="store_true", help="用模拟器，不连真实小车")
    ap.add_argument("--camera-ip", default=CAMERA_IP)
    ap.add_argument("--sound", action="store_true", help="打开蜂鸣器声音（默认静音，只亮灯）")
    ap.add_argument(
        "--target",
        choices=sorted(load_targets()),
        default="person",
        help="找什么（config/targets.json 里定义：模型、类别、增强、靠近参数）",
    )
    ap.add_argument(
        "--detector",
        choices=["auto", "yolo", "mock", "none"],
        default="auto",
        help="auto：模拟器用模拟检测，真机用 YOLO26n 基线",
    )
    ap.add_argument(
        "--no-drive",
        action="store_true",
        help="只转摄像头舵机，不发任何车轮指令（桌面上做识别/扫描实验）",
    )
    ap.add_argument(
        "--flip",
        choices=FLIPS,
        default=load_camera_flip(),
        help="摄像头装反时转正画面（默认读 config/camera.json，没有就是 none）",
    )
    ap.add_argument(
        "--log",
        action="store_true",
        help="模拟器也写运行记录（真车默认就写，在 captures/runs/）",
    )
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8080)
    args = ap.parse_args()

    app = App(
        args.camera_ip,
        args.mock,
        args.detector,
        sound=args.sound,
        target=args.target,
        drive=not args.no_drive,
        flip=args.flip,
        log_runs=True if args.log else None,
    )
    Handler.app = app
    app.start()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.daemon_threads = True
    print(f"控制台已启动（{'模拟器' if args.mock else '真实小车 ' + args.camera_ip}）")
    if args.no_drive:
        print("  只扫不走：车轮指令全部禁用，只转摄像头舵机")
    if app.runlog:
        print(f"  运行记录：{app.runlog.dir.relative_to(ROOT)}/")
    if app.net_warning:
        print(f"\n  !!! {app.net_warning}\n")
    if args.flip != "none":
        print(f"  画面翻转：{args.flip}")
    print(f"  电脑浏览器：http://localhost:{args.port}")
    for a in lan_addresses():
        print(f"  手机浏览器：http://{a}:{args.port}   （手机要和电脑连同一个网络）")
    try:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\n正在停车并退出…")
    finally:
        server.shutdown()
        app.close()


if __name__ == "__main__":
    main()
