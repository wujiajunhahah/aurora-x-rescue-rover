"""遥操稳定性（docs/TELEOP_GOAL.md）：人工接管、急停、一次只有一个任务、连续多轮、灯语、断网。

在进程里起一个真的控制台（模拟器 + HTTP 服务），按网页的方式发请求。
"""

import json
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

pytest.importorskip("cv2")  # 模拟摄像头要 OpenCV；CI 不装就跳过

from search_car import roam_runner  # noqa: E402
from search_car.protocol import Motion  # noqa: E402
from search_car.roam_runner import RoamRunner  # noqa: E402
from search_car.server import App, Handler  # noqa: E402


class Console:
    def __init__(self, app: App, runner: RoamRunner, base: str):
        self.app, self.runner, self.base = app, runner, base

    def post(self, path: str, body: dict | None = None) -> tuple[int, dict]:
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(body or {}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    @staticmethod
    def wait(cond, timeout: float = 5.0) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return True
            time.sleep(0.02)
        return cond()

    def start(self, stage: int, seconds: float = 60) -> None:
        assert self.wait(lambda: self.app.video_ok, 10)
        if stage:
            assert self.wait(lambda: self.app.worker.state == "ready", 10)
        code, r = self.post("/api/roam", {"action": "start", "stage": stage, "seconds": seconds})
        assert code == 200 and r["ok"], r
        app = self.app
        cruising = stage in (0, 3)

        def busy():
            return app.auto_token is not None and (
                app.ctl.cruise_speed > 0 if cruising else app.patrol.active
            )

        assert self.wait(busy, 10)

    def finished(self, timeout: float = 5.0) -> bool:
        return self.wait(lambda: not self.runner.running, timeout)


@pytest.fixture
def console(tmp_path, monkeypatch):
    monkeypatch.setattr(roam_runner, "ROOT", tmp_path)  # 每轮的帧和事件写到临时目录
    app = App("192.168.4.1", mock=True, detector="mock")
    app.recorder.out_dir = tmp_path / "recordings"
    runner = RoamRunner("person", mock=True)
    app.roam_runner = runner
    handler = type("H", (Handler,), {"app": app, "roam": runner})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    app.start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    c = Console(app, runner, f"http://127.0.0.1:{server.server_port}")
    try:
        yield c
    finally:
        runner.stop()
        runner.join(5)
        server.shutdown()
        app.close()


def test_touching_the_stick_takes_over_the_avoid_cruise(console):
    """S1：避障巡航中碰摇杆：自动任务立刻全停、灯琥珀色，车听手的；自动任务收尾不打断手动。"""
    c, app = console, console.app
    c.start(0)
    seq = app.override_seq
    code, r = c.post("/api/hold", {"motion": "backward"})
    assert code == 200 and r["ok"]
    assert app.ctl.cruise_speed == 0 and app.auto_token is None and app.override_seq == seq + 1
    assert app.actuator.last_signal == "stopped"
    samples, end = [], time.monotonic() + 1.5
    while time.monotonic() < end:  # 按住不放（网页每 140 ms 发一次）
        c.post("/api/hold", {"motion": "backward"})
        time.sleep(0.1)
        samples.append(app.world.motion)
    assert set(samples[2:]) == {Motion.BACKWARD}  # 找人偶收尾时没有插进一条停车
    assert c.finished() and app.override_seq == seq + 1
    assert app.actuator.last_signal == "stopped"
    assert c.runner.last["reason"] == "stopped by the console: Manual override"  # 记录说清为什么停
    assert not c.runner.last["failed"]
    assert c.post("/api/release")[1]["ok"]
    assert c.wait(lambda: app.world.motion == Motion.STOP, 1)


def test_estop_stops_search_latches_and_lights_amber(console):
    """S2：检索（阶段 3）中急停：车停、任务停、灯琥珀色；锁住，手动和开始都不行；解除后灯灭。"""
    c, app = console, console.app
    c.start(3)
    assert c.post("/api/estop")[1]["estopped"]
    assert app.auto_token is None and app.ctl.cruise_speed == 0
    assert app.actuator.last_signal == "stopped"
    assert c.wait(lambda: app.world.motion == Motion.STOP and not app.world.cruise, 1)
    assert c.finished()
    assert c.runner.last["reason"] == "stopped by the console: Emergency stop"
    assert not c.post("/api/hold", {"motion": "forward"})[1]["ok"]
    code, r = c.post("/api/roam", {"action": "start", "stage": 0})
    assert code == 409 and r["error"] == "emergency stop is active"
    time.sleep(0.3)
    assert app.world.motion == Motion.STOP
    c.post("/api/reset")
    assert not app.ctl.estopped and app.actuator.last_signal == "off"


@pytest.mark.parametrize("stage", [0, 1])
def test_estop_right_after_start_is_still_this_rounds_reason(console, monkeypatch, stage):
    """点开始后、找人偶线程领到令牌之前就急停（浸泡测试抓到）：不报错，原因照样是「控制台全停：急停」。"""
    c, app = console, console.app
    assert c.wait(lambda: app.video_ok and app.worker.state == "ready", 10)
    estopped, begin = threading.Event(), app.begin_auto

    def late_begin(who: str = "") -> int:
        estopped.wait(5)  # 让急停先到
        return begin(who)

    monkeypatch.setattr(app, "begin_auto", late_begin)
    code, r = c.post("/api/roam", {"action": "start", "stage": stage, "seconds": 20})
    assert code == 200 and r["ok"], r
    c.post("/api/estop")
    estopped.set()
    assert c.finished()
    assert not c.runner.error, c.runner.error
    assert c.runner.last["reason"] == "stopped by the console: Emergency stop"
    assert app.world.motion == Motion.STOP and not app.world.cruise
    c.post("/api/reset")


def test_stop_button_stops_the_search_and_turns_the_light_off(console):
    """「停止」：阶段 1 巡检中按停止 → 全停、灯灭（不是琥珀色），收尾也不会再改灯。"""
    c, app = console, console.app
    c.start(1)
    assert c.post("/api/stop_all")[1]["ok"]
    assert not app.patrol.active and app.auto_token is None
    assert app.actuator.last_signal == "off"
    assert c.finished()
    assert app.actuator.last_signal == "off" and app.world.light == "off"
    # 阶段 1 先察觉巡检被停（ABORTED）还是先察觉令牌作废看时机；原因都是控制台的那句，不算失败
    assert c.runner.last["reason"] == "stopped by the console: Stopped by user"
    assert not c.runner.last["failed"]


def test_one_task_at_a_time_and_a_page_release_does_not_stop_it(console):
    """S3：自动任务在跑时，别的开始都被拒；网页切后台发的「松手」不算停车；停了马上能再开。"""
    c, app = console, console.app
    c.start(0)
    for path, body in (
        ("/api/patrol", {"action": "start", "calibrate": False}),
        ("/api/cruise", {"action": "start"}),
        ("/api/calibrate", {}),
        ("/api/roam", {"action": "start", "stage": 0}),
    ):
        code, r = c.post(path, body)
        assert code == 409 and r["error"] == "another task is running", (path, r)
    assert c.post("/api/release")[1].get("ignored")
    time.sleep(0.4)
    assert app.ctl.cruise_speed > 0 and app.auto_token is not None
    assert c.post("/api/roam", {"action": "stop"})[1]["ok"]
    # 停了马上再开：控制台等上一轮收尾完再开，不报「已经在跑」
    code, r = c.post("/api/roam", {"action": "start", "stage": 0, "seconds": 60})
    assert code == 200 and r["ok"], r
    assert c.wait(lambda: app.ctl.cruise_speed > 0 and app.auto_token is not None)


def test_a_stale_token_is_refused_and_its_cleanup_ignored(console):
    """令牌：后开的任务作废前一个；作废的令牌发动作 → 409，发停车 → 忽略（不打断别人）。"""
    c, app = console, console.app
    t1 = c.post("/api/auto", {"action": "begin", "who": "a"})[1]["token"]
    t2 = c.post("/api/auto", {"action": "begin", "who": "b"})[1]["token"]
    code, r = c.post("/api/pulse", {"motion": "forward", "ms": 300, "token": t1})
    assert code == 409 and r["error"] == "taken over"
    assert c.post("/api/release", {"token": t1})[1].get("ignored")
    assert c.post("/api/pulse", {"motion": "rotate_left", "ms": 300, "token": t2})[1]["ok"]
    assert c.wait(lambda: app.world.motion == Motion.ROTATE_LEFT, 1)
    assert c.post("/api/hold", {"motion": "forward"})[1]["ok"]  # 人碰了摇杆
    assert app.auto_token is None  # 自动任务的脉冲被打断，车马上听手的
    assert c.wait(lambda: app.world.motion == Motion.FORWARD, 0.3)
    assert c.post("/api/pulse", {"motion": "rotate_left", "ms": 300, "token": t2})[0] == 409
    c.post("/api/release")


def test_rounds_run_back_to_back_and_light_follows_how_they_end(console):
    """S4 + S5：不用重启控制台连跑几轮；避障巡航到点 → 灯灭，检索没找到 → 琥珀色。"""
    c, app = console, console.app
    for _ in range(3):
        c.start(0, seconds=1)
        assert c.finished(5)
        assert app.actuator.last_signal == "off" and app.auto_token is None
    assert c.runner.rounds == 3
    c.start(3, seconds=1)
    assert c.finished(8)
    assert app.actuator.last_signal == "stopped"


def test_wifi_drop_stops_automation_once_and_the_light_catches_up(console):
    """S6：断网 2 s：自动任务只全停一次（不反复）；车靠心跳超时自己停；网通了以后车上的灯补上。"""
    c, app = console, console.app
    c.start(0)
    seq = app.override_seq
    app.link.down_until = time.monotonic() + 2.0
    assert c.wait(lambda: app.auto_token is None, 2)
    assert app.actuator.last_signal == "stopped"
    assert c.wait(lambda: not app.world.cruise and app.world.motion == Motion.STOP, 1.5)
    assert c.finished()
    assert c.wait(lambda: app.world.light == "stopped", 4)  # 断网时没送到的灯语补发了
    assert app.override_seq == seq + 1


def test_frozen_video_ends_the_round(console):
    """S6：画面卡住：看不见就别走，停车结束这一轮，灯琥珀色，说清原因。"""
    c, app = console, console.app
    c.start(0)
    app.reader.stall_until = time.monotonic() + 30
    assert c.finished(10)
    assert app.ctl.cruise_speed == 0 and app.actuator.last_signal == "stopped"
    st = c.runner.status()
    assert not st["error"] and any("camera lost" in e for e in st["events"]), st
    assert st["failed"] and "camera lost" in st["reason"]  # 网页「现在」显示琥珀色和原因
    code, r = c.post("/api/roam", {"action": "start", "stage": 0})
    assert code == 409 and r["error"] == "no video"


def test_manual_driving_when_idle_leaves_the_light_alone(console):
    c, app = console, console.app
    seq = app.override_seq
    assert c.post("/api/hold", {"motion": "forward"})[1]["ok"]
    assert c.wait(lambda: app.world.motion == Motion.FORWARD, 1)
    c.post("/api/release")
    assert c.wait(lambda: app.world.motion == Motion.STOP, 1)
    assert app.override_seq == seq and app.actuator.last_signal == "off"


def test_the_same_light_is_not_resent_right_away():
    """固件收到同一个灯语会从头再放（琥珀色会再响一声）：刚送到过的不重发，没送到的补发。"""
    from search_car.app import ControllerActuator

    class Ctl:
        def __init__(self):
            self.sent, self.ok = [], True

        def command(self, text):
            self.sent.append(text)
            return self.ok

    ctl = Ctl()
    act = ControllerActuator(ctl)
    act.signal("stopped")
    act.signal("stopped")
    assert len(ctl.sent) == 1
    act.signal("search")
    assert len(ctl.sent) == 2
    ctl.ok = False
    act.signal("found")
    act.resend_signal()  # 不到 1 s 不补发
    assert len(ctl.sent) == 3
    act._signal_at -= 1.0
    ctl.ok = True
    act.resend_signal()
    assert len(ctl.sent) == 4 and act.last_signal == "found"
    act.resend_signal()
    assert len(ctl.sent) == 4


def test_a_frame_that_just_arrived_counts_as_video():
    """画面年龄刚好四舍五入成 0.0 s 时，原来被当成「断了」（网页闪「画面断了」、开始被拒）。"""
    app = App("192.168.4.1", mock=True, detector="none")
    app.reader.connected = True
    app.hub.updated_at = time.monotonic()  # 刚到一帧
    assert app.hub.age() == 0.0 and app.video_ok
    app.hub.updated_at -= 3.5
    assert not app.video_ok
    app.hub.updated_at = 0.0  # 从没来过画面
    assert not app.video_ok


def _ir_hold(world, motion: Motion, seconds: float) -> bool:
    """按住遥控器 seconds 秒（遥控器约 110 ms 重发一次）；返回固件是不是都接受了。"""
    end, ok = time.monotonic() + seconds, True
    while time.monotonic() < end:
        ok = world.ir_press(motion) and ok
        time.sleep(0.11)
    return ok


def test_ir_remote_drives_when_idle_and_stops_on_release(console):
    """固件 v4：没有自动任务时遥控器能开车，松手 0.3 s 内停；控制台照样能录像。"""
    c, app = console, console.app
    assert c.wait(lambda: app.video_ok, 10)
    assert c.wait(lambda: app.world.ir_enabled, 3)
    assert c.post("/api/record", {"on": True})[1]["ok"]
    x0 = (app.world.x, app.world.z)
    assert _ir_hold(app.world, Motion.FORWARD, 0.8)
    assert app.world.motion == Motion.FORWARD
    assert c.wait(lambda: (app.world.step(), app.world.motion)[1] == Motion.STOP, 0.5)
    assert (app.world.x, app.world.z) != x0
    time.sleep(0.5)
    assert c.post("/api/record", {"on": False})[1]["file"]


def test_ir_remote_is_locked_during_tasks_and_estop(console):
    """自动任务进行中、急停中：遥控器不起作用；停止 / 解除后恢复。网页摇杆压过遥控器。"""
    c, app = console, console.app
    c.start(0)
    assert c.wait(lambda: not app.world.ir_enabled, 2)
    assert not app.world.ir_press(Motion.BACKWARD)
    assert app.world.cruise  # 巡航照常
    c.post("/api/stop_all")
    assert c.finished()
    assert c.wait(lambda: app.world.ir_enabled, 3)
    assert c.post("/api/estop")[1]["estopped"]
    assert not app.world.ir_enabled  # 急停先锁遥控器再停车
    assert not app.world.ir_press(Motion.FORWARD)
    assert app.world.motion == Motion.STOP
    c.post("/api/reset")
    assert c.wait(lambda: app.world.ir_enabled, 3)
    assert app.world.ir_press(Motion.ROTATE_LEFT)
    c.post("/api/hold", {"motion": "forward"})  # 网页摇杆一到，遥控器的动作让位
    assert c.wait(lambda: app.world.motion == Motion.FORWARD, 1)
    c.post("/api/release")


def test_camera_sweep_goes_back_and_forth_and_stops_on_manual_servo(console):
    """遥控拍视频时摄像头来回扫：在中心 ±45° 里来回；手动转摄像头 / 开始任务时停。"""
    c, app = console, console.app
    app.SWEEP_EVERY_S = 0.05
    center = app.patrol_cfg.servo_center
    assert c.post("/api/scan", {"on": True})[1]["sweep"]
    seen = set()
    end = time.monotonic() + 3
    while time.monotonic() < end and not ({center - 45, center + 45} <= seen):
        seen.add(app.ctl.servo_angle)
        time.sleep(0.02)
    assert {max(35, center - 45), min(145, center + 45)} <= seen
    c.post("/api/servo", {"angle": 100})
    assert not app.sweep_on and app.ctl.servo_angle == 100
    assert c.post("/api/scan", {"on": True})[1]["sweep"]
    c.start(0)
    assert c.wait(lambda: not app.sweep_on, 1)  # 自动任务开始：来回扫自己停
    code, r = c.post("/api/scan", {"on": True})
    assert code == 409
    c.post("/api/stop_all")
