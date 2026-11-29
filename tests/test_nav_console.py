"""导航真车适配器（ConsoleRobot）接在进程内的控制台模拟器上：看、扫、转、走都经控制台 HTTP 接口。"""

import threading
import time
from http.server import ThreadingHTTPServer

import pytest

pytest.importorskip("cv2")

from search_car.nav.console_robot import ConsoleRobot, ConsoleRobotConfig  # noqa: E402
from search_car.nav.speed import Step  # noqa: E402
from search_car.nav.types import FreeSpace  # noqa: E402
from search_car.server import App, Handler  # noqa: E402

OPEN = FreeSpace(tuple(range(-30, 31, 2)), (2.0,) * 31, 2.0)


@pytest.fixture
def console():
    app = App("192.168.4.1", mock=True, detector="auto", target="mannequin")
    app.start()
    for _ in range(100):  # 等模拟器出第一帧、检测器就绪
        if app.hub.jpeg and app.worker and app.worker.state == "ready":
            break
        time.sleep(0.05)
    Handler.app = app
    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    yield app, f"http://127.0.0.1:{http.server_address[1]}"
    http.shutdown()
    app.close()


def test_console_robot_drives_the_console(console):
    app, base = console
    robot = ConsoleRobot(base, lambda frame: OPEN, ConsoleRobotConfig(fresh_timeout_s=1.5))
    seen = robot.look()
    assert seen.free == OPEN and robot.servo == robot.center
    yaw0 = app.world.yaw
    robot.turn(45.0)
    assert abs(((app.world.yaw - yaw0 + 180) % 360) - 180) > 5  # 模拟车真的转了
    assert robot.forward(Step(0.1, 75, 600)) in (True, False)
    cmds = " ".join(m for _, m in app.ctl.log)
    assert "$6," in cmds or "$5," in cmds  # 原地旋转脉冲
    assert "$1," in cmds  # 前进脉冲
    robot.stop()
    assert app.ctl.estopped


def test_long_forward_is_split_into_allowed_pulses(console):
    """控制台单个脉冲最多 1000 ms：0.3 m（约 1.8 s）要拆成 2 段，不能被截短。"""
    app, base = console
    robot = ConsoleRobot(base, lambda frame: OPEN, ConsoleRobotConfig(fresh_timeout_s=1.0))
    n0 = len(app.ctl.log)
    robot.forward(Step(0.3, 75, 1764))
    fwd = [m for _, m in app.ctl.log[n0:] if m.startswith("$1,")]
    assert len(fwd) >= 2, fwd


def test_cruise_api_drives_the_mock_firmware(console):
    """/api/cruise：start 开固件巡航（心跳）、avoid 发 $N#、stop 退出；急停后拒绝开始。"""
    import json
    import urllib.request

    app, base = console
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def post(body):
        req = urllib.request.Request(base + "/api/cruise", data=json.dumps(body).encode())
        req.add_header("Content-Type", "application/json")
        try:
            with opener.open(req, timeout=5) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as exc:
            return json.loads(exc.read())

    assert post({"action": "start", "speed": 75, "wall": 150})["ok"]
    time.sleep(0.6)
    assert app.ctl.cruise_speed == 75 and app.world.cruise == 75
    assert post({"action": "avoid"})["ok"]
    assert post({"action": "stop"})["ok"]
    time.sleep(0.2)
    assert app.ctl.cruise_speed == 0 and app.world.cruise == 0
    cmds = [m for _, m in app.ctl.log]
    assert any(m.startswith("$M75#") for m in cmds) and any(m.startswith("$N#") for m in cmds)
    assert any(m.startswith("$V150#") for m in cmds)
    app.ctl.estop()
    assert not post({"action": "start"})["ok"]
