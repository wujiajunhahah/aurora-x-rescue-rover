"""等 Mac 连上摄像头热点后，自动测试视频流和控制通道，结果写入日志。

用法: .venv/bin/python tools/probe_car.py [--move]
不需要联网；可在后台运行，连上热点后自动开始。
"""

import socket
import subprocess
import sys
import time
from pathlib import Path

import cv2
import websocket

CAM_IP = "192.168.4.1"
STREAM_URL = f"http://{CAM_IP}:81/stream"
WS_URL = f"ws://{CAM_IP}:2080/ws"
ROOT = Path(__file__).resolve().parent.parent
LOG = ROOT / "captures" / "probe_log.txt"


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with LOG.open("a") as f:
        f.write(line + "\n")


def on_camera_ap():
    out = subprocess.run(["ifconfig", "en0"], capture_output=True, text=True).stdout
    return "inet 192.168.4." in out


def send(cmd):
    ws = websocket.create_connection(WS_URL, timeout=3)
    ws.send(cmd)
    ws.close()


def test_stream():
    cap = cv2.VideoCapture(STREAM_URL)
    if not cap.isOpened():
        log("视频流: 打开失败")
        return
    t0, n, frame = time.time(), 0, None
    while time.time() - t0 < 6:
        ok, f = cap.read()
        if not ok:
            break
        n, frame = n + 1, f
    cap.release()
    if frame is None:
        log("视频流: 没读到帧")
        return
    cv2.imwrite(str(ROOT / "captures" / "probe_frame.jpg"), frame)
    log(f"视频流: OK {frame.shape[1]}x{frame.shape[0]} {n / (time.time() - t0):.1f}fps")


def test_ws_raw():
    """WebSocket 握手失败时，用原始 TCP 看服务端到底回了什么。"""
    hs = (
        f"GET /ws HTTP/1.1\r\nHost: {CAM_IP}:2080\r\nUpgrade: websocket\r\n"
        "Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
        "Sec-WebSocket-Version: 13\r\n\r\n"
    ).encode()
    for name, payload in (("WS握手", hs), ("HTTP GET", b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")):
        s = socket.socket()
        s.settimeout(3)
        try:
            s.connect((CAM_IP, 2080))
            s.sendall(payload)
            log(f"2080 {name} 回包: {s.recv(300)[:200]!r}")
        except Exception as e:
            log(f"2080 {name}: {type(e).__name__} {e}")
        finally:
            s.close()


def test_control(move):
    try:
        send("$7,0,0,0#")
        log("控制: 停车指令发送成功 (WebSocket)")
    except Exception as e:
        log(f"控制: WebSocket 失败 {type(e).__name__} {e}")
        test_ws_raw()
        return
    if not move:
        return
    for name, cmd in (("左旋", "$5,0,0,0#"), ("右旋", "$6,0,0,0#"), ("前进", "$1,0,0,0#")):
        send(cmd)
        time.sleep(0.3)
        send("$7,0,0,0#")
        log(f"控制: {name} 0.3s 后已停车")
        time.sleep(1.0)


def main():
    move = "--move" in sys.argv
    LOG.parent.mkdir(exist_ok=True)
    log(f"等待连接摄像头热点 (最多 10 分钟), move={move}")
    deadline = time.time() + 600
    while not on_camera_ap():
        if time.time() > deadline:
            log("超时: 未检测到 192.168.4.x，退出")
            return
        time.sleep(2)
    log("已检测到热点，等待 3 秒稳定")
    time.sleep(3)
    test_stream()
    test_control(move)
    log("测试结束，可以切回家里 WiFi")


if __name__ == "__main__":
    main()
