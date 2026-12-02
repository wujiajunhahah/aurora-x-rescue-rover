"""控制台应用：装配取流、检测、巡检、运动控制、标定、运行记录（HTTP 路由在 server.py）。"""

from __future__ import annotations

import threading
import time
from dataclasses import asdict
from pathlib import Path

from .calibrate import Calibrator
from .camera import FrameHub, MjpegReader, Recorder
from .link import MotionController, WsLink
from .mock import MockCamera, MockLink, MockTrace, MockWorld
from .netcheck import route_warning
from .patrol import Patrol, viewpoints_around
from .protocol import (
    Light,
    Motion,
    encode_arrival,
    encode_estop_distance,
    encode_light,
    encode_sound,
    encode_watchdog,
)
from .runlog import RunLogger
from .settings import load_patrol_config, save_patrol_calibration
from .targets import get_target
from .vision import DetectionWorker, MockDetector, build_detector

ROOT = Path(__file__).resolve().parents[2]
CAPTURES = ROOT / "captures"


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

    def backward(self, ms: int) -> bool:
        if not self.drive:
            return False
        return self.ctl.pulse(Motion.BACKWARD, ms)

    def strafe(self, direction: int, ms: int) -> bool:
        """麦轮横移 ms 毫秒；direction=+1 向右，-1 向左（靠近途中绕障碍物，D-053）。"""
        if not self.drive:
            return False
        return self.ctl.pulse(Motion.STRAFE_RIGHT if direction > 0 else Motion.STRAFE_LEFT, ms)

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
        sound: bool = True,
        volume: int = 10,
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
        self.trace = MockTrace.from_env(self.world) if self.world else None  # 演示动画的逐帧轨迹
        # 固件 v2 的看门狗与超声波急停；官方固件会忽略这两条
        self.muted = not sound  # 默认开声音（--mute 静音）
        self.volume = max(1, min(10, volume))  # 1~10，默认最大；网页滑块可调（固件 v3）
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
        self.patrol.release_arrival()  # 上一个控制台到达后留下的锁定：不解开，前进 / 巡航都走不动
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
        if self.trace:
            self.trace.close()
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
                if self.trace:
                    rec = self.recorder.path.name if self.recorder.active else None
                    self.trace.tick(self.patrol.status(), rec)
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
        return (
            encode_watchdog(600),
            encode_estop_distance(15),
            encode_sound(not self.muted, self.volume),
        )

    def set_muted(self, muted: bool, volume: int | None = None) -> None:
        self.muted = muted
        if volume is not None:
            self.volume = max(1, min(10, int(volume)))
        self.ctl.firmware_config = self._firmware_config()
        self.ctl.command(encode_sound(not muted, self.volume))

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

    def cruise(self, speed: int) -> bool:
        """开固件避障巡航。先解到达锁定：上一轮到达后，固件把前进改成停车，
        巡航会原地不动（12-02 17:36）。"""
        self.patrol.release_arrival()
        return self.ctl.cruise(speed)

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
            "signal": {
                "last": self.actuator.last_signal,
                "muted": self.muted,
                "volume": self.volume,
            },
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
