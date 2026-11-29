"""网页控制台（``server.py``）的客户端：所有工具和导航适配器都经它和控制台说话。

只做这几件事，不含任何业务逻辑：
- HTTP：``api(base, path, body)``（不走系统代理：代理 TUN 会截获本机流量）、取画面；
- 起停控制台进程：``start_console`` / ``stop_console``（停 = SIGINT，控制台收尾时先发停车）；
- 等待：``wait_until``、``wait_for_stream``、``wait_for_detector``；
- 上车前的网络检查：``preflight``（流量走代理 TUN、连不上摄像头都直接退出）。
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CAMERA = "192.168.4.1"
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 不走代理


def api(base: str, path: str, body: dict | None = None, timeout: float = 5):
    """GET（body 为 None）或 POST JSON；``.jpg`` 返回原始字节，其余返回解析后的 JSON。"""
    req = urllib.request.Request(base + path, method="POST" if body is not None else "GET")
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        req.add_header("Content-Type", "application/json")
    with _OPENER.open(req, data=data, timeout=timeout) as r:
        raw = r.read()
    return raw if path.endswith(".jpg") else json.loads(raw)


def frame_jpeg(base: str) -> bytes:
    return api(base, "/api/frame.jpg")


def frame_bgr(base: str):
    import cv2
    import numpy as np

    return cv2.imdecode(np.frombuffer(frame_jpeg(base), np.uint8), cv2.IMREAD_COLOR)


def wait_until(fn: Callable[[], object], timeout: float, every: float = 0.5):
    """反复调用 fn 直到返回真值（网络错误当作还没好），超时返回 None。"""
    t_end = time.monotonic() + timeout
    while time.monotonic() < t_end:
        try:
            v = fn()
            if v:
                return v
        except OSError:
            pass
        time.sleep(every)
    return None


def free_port(start: int = 8090) -> int:
    for port in range(start, start + 20):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    raise SystemExit("no free port for the console")


def start_console(
    log_path: Path, *args: str, mock: bool = False, host: str = "127.0.0.1"
) -> tuple[subprocess.Popen, str]:
    """后台起一个控制台（自己找空闲端口），输出追加到 log_path。返回 (进程, 地址)。

    args 原样传给 ``python -m search_car.server``，例如 ``"--no-drive", "--detector", "none"``。
    """
    port = free_port()
    cmd = [sys.executable, "-m", "search_car.server", "--port", str(port), "--host", host, *args]
    if mock:
        cmd.append("--mock")
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    log = open(log_path, "a")  # noqa: SIM115  进程活多久，日志文件就开多久
    proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    return proc, f"http://{host}:{port}"


def stop_console(proc: subprocess.Popen | None, timeout: float = 10) -> None:
    """等同 Ctrl+C：控制台正常收尾（先发停车再退出）；超时强杀。"""
    if proc is None or proc.poll() is not None:
        return
    proc.send_signal(signal.SIGINT)
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()


def wait_for_stream(base: str, timeout: float = 30) -> dict | None:
    """等控制台起来并且有画面；返回那一刻的状态，超时 None。"""
    return wait_until(
        lambda: (s := api(base, "/api/status")) and s["stream"]["connected"] and s, timeout
    )


def wait_for_detector(base: str, timeout: float = 120) -> str:
    """等检测模型加载完（第一次可能要一分钟）；返回最终状态 ready / failed / 超时时的状态。"""
    wait_until(
        lambda: api(base, "/api/status")["detector"]["state"] in ("ready", "failed"), timeout
    )
    return api(base, "/api/status")["detector"]["state"]


def preflight(camera: str = CAMERA) -> list[str]:
    """上车前查网络：发往小车的流量不能走代理 TUN（会被截获），摄像头视频端口要连得上。"""
    route = subprocess.run(["route", "-n", "get", camera], capture_output=True, text=True).stdout
    iface = next(
        (ln.split(":", 1)[1].strip() for ln in route.splitlines() if "interface:" in ln), "?"
    )
    if iface.startswith("utun"):
        raise SystemExit(f"发往小车的流量走 {iface}（代理 TUN）：先退出 FlClash 再运行")
    with socket.socket() as s:
        s.settimeout(3)
        if s.connect_ex((camera, 81)) != 0:
            raise SystemExit(
                f"连不上摄像头 {camera}：电脑要连 Yahboom_ESP32_WIFI，摄像头串口线插好、电池打开"
            )
    return [f"route to car: {iface}", "camera reachable"]
