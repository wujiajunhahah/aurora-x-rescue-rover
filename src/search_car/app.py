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
        self._signal_at, self._signal_ok = -1e9, True
        self._signal_lock = threading.Lock()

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
        with self._signal_lock:
            now = time.monotonic()
            if pattern == self.last_signal and self._signal_ok and now - self._signal_at < 1.5:
                return  # 刚送到过同一个灯语：固件会从头再放一遍（琥珀色会响两声），不重发
            self.last_signal, self._signal_at = pattern, now
            self._signal_ok = self.ctl.command(encode_light(Light[pattern.upper()]))

    def resend_signal(self) -> None:
        """上一个灯语没送到（WiFi 断了一下）：每秒补发一次，直到车上的灯和网页显示的一致。"""
        if not self._signal_ok and time.monotonic() - self._signal_at >= 1.0:
            self.signal(self.last_signal)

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
        self.ctl.ir_enabled = True  # 固件 v4 红外遥控：控制台接管开关（急停 / 自动任务中关）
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
        # 自动任务令牌（遥操分支）：找人偶 / 避障巡航开始时领一个，之后的运动请求都带着它。
        # 人工接管、全部停止、急停都会作废令牌：自动任务的请求被拒、自己停下，不会和手动抢控制；
        # 新领令牌也会作废旧的：网页和 find.py 不会同时控制一辆车
        self.auto_lock = threading.RLock()  # server.py 查令牌和执行自动任务指令时也拿这把锁
        self._token_seq = 0
        self.auto_token: int | None = None
        self.auto_who = ""
        self.override_seq = 0  # 人工接管 / 全部停止 / 急停的次数（网页据此弹提示）
        self.stop_reason = ""  # 最近一次全停的原因（英文，网页 zh.js 翻译）
        self.roam_runner = None  # 网页「检索 / 避障」的后台任务（server.py 装上；测试里可以没有）
        self._link_lost = False  # 这次断联已经全停过
        # 遥控时摄像头来回扫（拍视频用）：中心左右各 SWEEP_HALF_DEG，每 SWEEP_EVERY_S 挪一步。
        # 不算自动任务（红外和摇杆照常能用）；手动转摄像头、开始自动任务、急停时自动关
        self.sweep_on, self._sweep_dir, self._sweep_next = False, 1, 0.0

    SWEEP_HALF_DEG, SWEEP_STEP_DEG, SWEEP_EVERY_S = 45, 15, 0.6

    def set_sweep(self, on: bool) -> bool:
        """摄像头来回扫开 / 关；急停或自动任务进行中开不了。"""
        if on and (self.ctl.estopped or self.automation_active):
            return False
        self.sweep_on, self._sweep_next = on, 0.0
        if not on:
            self.ctl.set_servo(self.patrol_cfg.servo_center)  # 扫完摄像头回正
        return True

    def _sweep_step(self, now: float) -> None:
        if not self.sweep_on:
            return
        if self.ctl.estopped or self.automation_active:
            self.sweep_on = False
            return
        if now < self._sweep_next:
            return
        self._sweep_next = now + self.SWEEP_EVERY_S
        c = self.patrol_cfg.servo_center
        lo, hi = max(35, c - self.SWEEP_HALF_DEG), min(145, c + self.SWEEP_HALF_DEG)
        angle = self.ctl.servo_angle + self._sweep_dir * self.SWEEP_STEP_DEG
        if not lo <= angle <= hi:
            self._sweep_dir = -self._sweep_dir
            angle = max(lo, min(hi, angle))
        self.ctl.set_servo(angle)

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
                if self.ctl.fail_streak < 3:
                    self._link_lost = False
                elif not self._link_lost and self.automation_active:
                    # 指令连续发不出去（WiFi 断了）：自动任务全停一次、灯琥珀色
                    # （灯也可能发不到，固件看门狗会停车）；发送恢复前不重复停
                    self._link_lost = True
                    self.stop_all("Commands are not reaching the car (WiFi lost?)", light="stopped")
                # 红外遥控（固件 v4）只在没有急停、没有自动任务时开着：遥控器不会和自动任务抢车
                self.ctl.ir_enabled = not self.ctl.estopped and not self.automation_active
                self._sweep_step(time.monotonic())
                self.patrol.step(time.monotonic())
                self.actuator.resend_signal()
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

    # ---------------- 谁在控制车（遥操分支）----------------
    def begin_auto(self, who: str = "") -> int:
        """自动任务开始：发一个新令牌，旧令牌作废（后开的接管前一个，同时只有一个自动任务）。"""
        with self.auto_lock:
            self._token_seq += 1
            self.auto_token, self.auto_who = self._token_seq, who
            return self.auto_token

    def end_auto(self, token: int | None) -> None:
        with self.auto_lock:
            if token is not None and token == self.auto_token:
                self.auto_token, self.auto_who = None, ""

    def auto_ok(self, token) -> bool:
        """自动任务的这条请求还算数吗：令牌被作废（人工接管、停止、急停）就不算。"""
        with self.auto_lock:
            return token is not None and token == self.auto_token

    @property
    def automation_active(self) -> bool:
        runner = self.roam_runner
        return bool(
            self.auto_token is not None
            or (runner is not None and runner.active)  # 叫停后线程收尾的那一小会儿不算
            or self.patrol.active
            or self.calibrating
            or self.ctl.cruise_speed
        )

    def stop_all(self, reason: str, light: str = "off") -> None:
        """停掉一切自动任务（找人偶、避障巡航、巡检、标定），车停下，灯设成 light。

        light：用户按停止 / 切模式 → off；人工接管、急停 → stopped（琥珀色 + 一声低音）。
        """
        with self.auto_lock:
            self.auto_token, self.auto_who = None, ""
            self.override_seq, self.stop_reason = self.override_seq + 1, reason
        if self.roam_runner is not None:
            self.roam_runner.stop()
        self.cancel_calibration()
        if self.patrol.active:
            self.patrol.stop(reason, by_user=light == "off")  # 巡检自己会设灯
        else:
            if self.patrol.armed:
                self.patrol.release_arrival()
            self.actuator.signal(light)
        self.ctl.release()  # 也打断自动任务正在做的脉冲：手动指令马上生效
        self.ctl._note(f"all tasks stopped: {reason}")

    def manual_input(self) -> None:
        """摇杆、小步、摄像头这些手动输入：自动任务在跑 → 人工接管（全停、琥珀色）；
        没在跑 → 只解开到达锁定（到达后手动开回来）。"""
        if self.automation_active:
            self.stop_all("Manual override", light="stopped")
        elif self.patrol.armed:
            self.patrol.release_arrival()

    def estop(self) -> None:
        """急停：锁住运动，作废自动任务，灯琥珀色。"""
        self.ctl.estop()
        with self.auto_lock:
            self.auto_token, self.auto_who = None, ""
            self.override_seq, self.stop_reason = self.override_seq + 1, "Emergency stop"
        if self.roam_runner is not None:
            self.roam_runner.stop()
        self.cancel_calibration()
        self.actuator.signal("stopped")

    def reset_estop(self) -> None:
        self.ctl.reset()
        if not self.automation_active:
            self.actuator.signal("off")

    @property
    def video_ok(self) -> bool:
        """摄像头连着、3 s 内来过新画面。（age 刚好是 0.0 也算有画面：别写成 `age or 99`）"""
        age = self.hub.age()
        return bool(self.reader.connected) and age is not None and age < 3

    def manual_override(self) -> None:
        """旧名字（兼容）：等于 manual_input()。"""
        self.manual_input()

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
                "connected": self.video_ok,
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
            "auto": {
                "token": self.auto_token,
                "who": self.auto_who,
                "override": self.override_seq,
                "reason": self.stop_reason,
                "active": self.automation_active,
            },
            "sweep": self.sweep_on,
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
