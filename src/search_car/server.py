"""手机/电脑控制台的后端：只用标准库的 HTTP 服务（路由在这里，应用装配在 app.py）。

    python -m search_car.server --mock                 # 没有小车，用模拟器调界面
    python -m search_car.server --camera-ip 192.168.4.1  # 真实小车（电脑已连摄像头热点）

电脑同时是视频分发者和安全层：浏览器 → 本服务 → 摄像头。手机停止心跳、断网、切后台，
本服务都会在 ttl 内发停车指令（官方固件自己没有超时停车）。
"""

# ruff: noqa: E402  先设 YOLO_OFFLINE 再导入（app → vision → ultralytics）
from __future__ import annotations

import os

# ultralytics 一 import 就解析两个 DNS 域名查在不在线（utils.ONLINE）。小车热点没外网、DNS 不回，
# 每个要等到超时：2026-11-30 真车上检测器加载从 2 s 变成 63 s。权重都在本机，控制台永远不需要联网。
os.environ.setdefault("YOLO_OFFLINE", "1")

import argparse
import json
import socket
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from .app import CAPTURES, App, ControllerActuator  # noqa: F401  兼容旧的 server.App 等导入
from .camera import FLIPS, save_snapshot
from .netcheck import route_warning
from .protocol import (
    CAMERA_IP,
    Light,
    Motion,
    encode_avoid_now,
    encode_wall,
)
from .roam_runner import RoamRunner
from .settings import load_camera_flip, load_patrol_config, save_patrol_calibration  # noqa: F401
from .targets import load_targets

ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = ROOT / "web"

MOTIONS = {
    "forward": Motion.FORWARD,
    "backward": Motion.BACKWARD,
    "left": Motion.STRAFE_LEFT,
    "right": Motion.STRAFE_RIGHT,
    "rotate_left": Motion.ROTATE_LEFT,
    "rotate_right": Motion.ROTATE_RIGHT,
}


class Handler(SimpleHTTPRequestHandler):
    app: App
    roam: RoamRunner | None = None  # 网页「避障搜索」；没装（测试、旧入口）时控制台照常工作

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
            roam = self.roam.status() if self.roam is not None else None
            return self._json({**self.app.status(), "roam": roam})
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
        if path in ("/api/hold", "/api/pulse", "/api/cruise") and not self.app.drive:
            return self._json({"ok": False, "error": "driving disabled (--no-drive)"}, 403)
        if "token" not in body or path in ("/api/record", "/api/auto"):
            return self._post(path, body, auto=False)  # 没有令牌 = 人在网页上操作（或旧工具）
        # 自动任务（找人偶 / 避障）发的：查令牌和执行在同一把锁里，
        # 人工接管 / 停止 / 急停作废令牌以后，这个任务的指令一条也不会再生效
        with self.app.auto_lock:
            if self.app.auto_ok(body["token"]):
                return self._post(path, body, auto=True)
        if path in ("/api/release", "/api/stop_all") or body.get("action") in ("stop", "end"):
            # 控制台已经替它停过车了；再停一次会打断人的手动操作或新开的任务
            return self._json({"ok": True, "ignored": "task already stopped"})
        return self._json({"ok": False, "error": "taken over"}, 409)

    def _post(self, path: str, body: dict, auto: bool):
        """auto：带着有效令牌的自动任务指令；False = 人（网页 / 键盘 / 旧工具）。"""
        ctl = self.app.ctl
        busy = {"ok": False, "error": "another task is running"}  # 一次只有一个任务：先停当前的
        if path == "/api/hold":
            motion = MOTIONS.get(body.get("motion", ""))
            if motion is None:
                return self._json({"error": "unknown motion"}, 400)
            if not auto:
                self.app.manual_input()
            return self._json({"ok": ctl.hold(motion)})
        if path == "/api/release":
            if not auto and self.app.automation_active:
                # 页面切后台 / 失焦时会自动发一条「松手」：自动任务在跑时不算停车指令
                # （要停用「停止」或急停；碰摇杆、键盘会人工接管）
                return self._json({"ok": True, "ignored": "automation running"})
            return self._json({"ok": ctl.release()})
        if path == "/api/pulse":
            motion = MOTIONS.get(body.get("motion", ""))
            if motion is None:
                return self._json({"error": "unknown motion"}, 400)
            if not auto:
                self.app.manual_input()
            return self._json({"ok": ctl.pulse(motion, int(body.get("ms", 200)))})
        if path == "/api/patrol":
            if body.get("action") == "start":
                if ctl.estopped:
                    return self._json({"ok": False, "error": "emergency stop is active"}, 409)
                if not auto and self.app.automation_active:
                    return self._json(busy, 409)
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
                self.app.patrol.start(time.monotonic(), sweeps=int(body.get("sweeps", 0)))
                return self._json({"ok": True})
            self.app.cancel_calibration()
            self.app.patrol.stop("Stopped by user", by_user=True)
            return self._json({"ok": True})
        if path == "/api/cruise":  # 固件 v3 避障巡航（方案 D）：start / stop / avoid
            action = body.get("action")
            if action == "start":
                if ctl.estopped:
                    return self._json({"ok": False, "error": "emergency stop is active"}, 409)
                if not auto and self.app.automation_active:
                    return self._json(busy, 409)
                if self.app.patrol.active or self.app.calibrating:
                    return self._json({"ok": False, "error": "stop the patrol first"}, 409)
                if "wall" in body:
                    ctl.command(encode_wall(int(body["wall"])))
                return self._json({"ok": self.app.cruise(int(body.get("speed", 75)))})
            if action == "avoid":
                ctl.command(encode_avoid_now())
                return self._json({"ok": True})
            if not auto and self.app.automation_active:
                # 人（旧工具）停巡航时别的自动任务在跑：按「停止」全停，这一轮才记得清为什么停
                self.app.stop_all("Stopped by user", light="off")
                return self._json({"ok": True})
            return self._json({"ok": ctl.release()})
        if path == "/api/servo_center":  # 当前角度设为「摄像头正对车头」，立即生效并保存
            angle = max(35, min(145, int(body.get("angle", ctl.servo_angle))))
            self.app.set_servo_center(angle)
            return self._json({"ok": True, "servo_center": angle})
        if path == "/api/calibrate":
            if ctl.estopped:
                return self._json({"ok": False, "error": "emergency stop is active"}, 409)
            if self.app.automation_active:
                return self._json(busy, 409)
            return self._json({"ok": self.app.calibrate(then_patrol=False)})
        if path == "/api/signal":
            pattern = str(body.get("pattern", "off")).lower()
            if pattern.upper() not in Light.__members__:
                return self._json({"error": "unknown pattern"}, 400)
            self.app.actuator.signal(pattern)
            return self._json({"ok": True, "pattern": pattern})
        if path == "/api/sound":
            self.app.set_muted(not bool(body.get("on", True)), body.get("volume"))
            return self._json({"ok": True, "muted": self.app.muted, "volume": self.app.volume})
        if path == "/api/estop":
            self.app.estop()
            return self._json({"ok": True, "estopped": True})
        if path == "/api/reset":
            self.app.reset_estop()
            return self._json({"ok": True, "estopped": False})
        if path == "/api/stop_all":  # 网页「停止」、切模式、Esc：停掉一切自动任务，灯灭（不锁）
            self.app.stop_all(str(body.get("reason") or "Stopped by user"), light="off")
            return self._json({"ok": True})
        if path == "/api/auto":  # 自动任务领 / 还令牌（roam.py 用）
            if body.get("action") == "begin":
                token = self.app.begin_auto(str(body.get("who", "")))
                # override：现在的全停计数，这一轮结束时比一比就知道是不是控制台停的
                return self._json({"ok": True, "token": token, "override": self.app.override_seq})
            self.app.end_auto(body.get("token"))
            return self._json({"ok": True})
        if path == "/api/scan":  # 遥控时摄像头来回扫（拍视频用）
            if body.get("on") and ctl.estopped:
                return self._json({"ok": False, "error": "emergency stop is active"}, 409)
            if body.get("on") and self.app.automation_active:
                return self._json(busy, 409)
            ok = self.app.set_sweep(bool(body.get("on")))
            return self._json({"ok": ok, "sweep": self.app.sweep_on})
        if path == "/api/servo":
            if not auto:
                self.app.manual_input()  # 自动任务中手动转摄像头 = 人工接管
                self.app.sweep_on = False  # 手动转摄像头：停掉来回扫
            return self._json({"ok": True, "angle": ctl.set_servo(int(body.get("angle", 90)))})
        if path == "/api/snapshot":
            jpeg = self.app.hub.jpeg
            if not jpeg:
                return self._json({"error": "no frame"}, 503)
            saved = save_snapshot(jpeg, CAPTURES / "snapshots")
            return self._json({"ok": True, "file": saved.name})
        if path == "/api/roam":  # 网页上的「避障搜索」：start / stop
            if self.roam is None:
                return self._json({"ok": False, "error": "search runner not available"}, 404)
            if body.get("action") == "start":
                if ctl.estopped:
                    return self._json({"ok": False, "error": "emergency stop is active"}, 409)
                stage = int(body.get("stage", 1))
                # 避障巡航（阶段 0）不用检测器
                if stage != 0 and (self.app.worker is None or self.app.worker.state != "ready"):
                    return self._json({"ok": False, "error": "detector not ready"}, 409)
                if self.app.automation_active:
                    return self._json(busy, 409)
                if not self.app.video_ok:  # 看不见就别走
                    return self._json({"ok": False, "error": "no video"}, 409)
                self.roam.join(3.0)  # 上一轮刚叫停、还在收尾（停车、停录像、记总表）：等它收完
                if self.roam.running:
                    return self._json({"ok": False, "error": "already running"}, 409)
                keys = ("stage", "leg_m", "area_m", "wall", "seconds")
                opts = {k: body[k] for k in keys if k in body}
                base = f"http://127.0.0.1:{self.server.server_port}"
                # 起点记下控制台的全停计数；返回 False = 另一个页面同一瞬间先点了开始
                if not self.roam.start(base, override=self.app.override_seq, **opts):
                    return self._json({"ok": False, "error": "already running"}, 409)
                return self._json({"ok": True})
            self.app.stop_all("Stopped by user", light="off")
            return self._json({"ok": True})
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
    ap.add_argument("--mute", action="store_true", help="静音（只亮灯）；默认开声音、最大音量")
    ap.add_argument("--sound", action="store_true", help="旧参数，现在默认就开声音")
    ap.add_argument("--volume", type=int, default=10, help="音量 1~10（默认 10 = 最大）")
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
        sound=not args.mute,
        volume=args.volume,
        target=args.target,
        drive=not args.no_drive,
        flip=args.flip,
        log_runs=True if args.log else None,
    )
    Handler.app = app
    Handler.roam = RoamRunner(args.target, mock=args.mock)
    app.roam_runner = Handler.roam  # 人工接管 / 停止 / 急停时一起停掉网页上的任务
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
