"""一键就绪自检：出发前确认离线也能跑，到现场确认能连上小车。车不会动。

    cd "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car"
    ../.venv/bin/python tools/ready_check.py          # 出发前（有网时）：在断网沙盒里查软件，约 5 分钟
    ../.venv/bin/python tools/ready_check.py --car    # 到现场：连上小车热点后再查网络、摄像头、USB 串口

出发前模式在 macOS 沙盒里运行（除本机外一律不能外连，代理变量清空），等于在飞机上跑：
这里全绿，现场就不需要任何下载。每次结果存在 captures/ready/ready_<时间>.txt。
"""

# ruff: noqa: E501  中文长句不拆行
from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

PROXY_VARS = ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy")
SANDBOX = """(version 1)
(allow default)
(deny network-outbound (remote ip "*:*"))
(allow network-outbound (remote ip "localhost:*"))
(allow network-outbound (remote unix-socket))
"""
FLAG = "READY_CHECK_SANDBOXED"


class Check:
    """收集每一项的结果：ok / warn / fail，加一句说明和修法。"""

    def __init__(self) -> None:
        self.rows: list[tuple[str, str, str, str]] = []

    def add(self, level: str, name: str, detail: str, fix: str = "") -> None:
        mark = {"ok": "✅", "warn": "⚠️ ", "fail": "❌"}[level]
        self.rows.append((level, name, detail, fix))
        print(
            f"{mark} {name}：{detail}" + (f"\n     → {fix}" if fix and level != "ok" else ""),
            flush=True,
        )

    def run(self, name: str, fn, fix: str = "") -> None:
        t0 = time.monotonic()
        try:
            level, detail = fn()
        except Exception as exc:  # noqa: BLE001  一项出错不影响后面
            level, detail = "fail", f"{type(exc).__name__}: {exc}"
        self.add(level, name, f"{detail}（{time.monotonic() - t0:.0f} s）", fix)

    @property
    def failed(self) -> int:
        return sum(r[0] == "fail" for r in self.rows)


# ---------------- 软件（出发前） ----------------
def check_deps():
    import cv2  # noqa: F401
    import numpy  # noqa: F401
    import requests  # noqa: F401
    import torch
    import ultralytics
    import websocket  # noqa: F401

    return (
        "ok",
        f"Python {sys.version.split()[0]}，torch {torch.__version__}，ultralytics {ultralytics.__version__}",
    )


def check_detectors():
    """targets.json 里每个目标：权重在本地、离线能加载、能推理一帧。"""
    import numpy as np

    from search_car.targets import DEMO_TARGET, load_targets, weights_path
    from search_car.vision import build_detector

    frame = np.full((240, 320, 3), 128, np.uint8)
    ok, skipped = [], []
    for name, t in load_targets().items():
        weights = weights_path(t)
        if not weights.exists():
            skipped.append(f"{name}（缺 {weights.name}）")
            continue
        det = build_detector(t.detector)
        det.detect(frame)
        t0 = time.monotonic()
        det.detect(frame)
        ok.append(f"{name} {1000 * (time.monotonic() - t0):.0f} ms")
    if not any(x.startswith(f"{DEMO_TARGET} ") for x in ok):
        return "fail", f"演示目标 {DEMO_TARGET} 加载不了（缺权重就从训练它的电脑拷到 models/）"
    detail = "、".join(ok)
    if skipped:
        return "ok", f"{detail}（没训练、不用的：{'、'.join(skipped)}）"
    return "ok", detail


def check_console():
    """控制台 + 真 YOLO（模拟画面）：检测器就绪，网页和画面接口能打开。"""
    import urllib.request

    from search_car.console_client import (
        api,
        start_console,
        stop_console,
        wait_for_detector,
        wait_for_stream,
    )
    from search_car.targets import DEMO_TARGET

    log = Path(tempfile.gettempdir()) / "ready_check_console.log"
    proc, base = start_console(log, "--target", DEMO_TARGET, "--detector", "yolo", mock=True)
    try:
        if not wait_for_stream(base):
            return "fail", f"控制台没起来，看 {log}"
        state = wait_for_detector(base)
        if state != "ready":
            return "fail", f"检测器 {state}，看 {log}"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for path in ("/", "/app.js", "/app.css", "/api/frame.jpg"):
            with opener.open(base + path, timeout=5) as r:
                r.read()
        fps = api(base, "/api/status")["stream"].get("fps")
        return "ok", f"检测器就绪，网页 / 画面接口正常，画面 {fps} 帧/秒"
    finally:
        stop_console(proc)


def check_rehearsal():
    """方案 D 全流程模拟演练（--mock --yes --quick），每一步都要 ok。"""
    before = set(glob.glob(str(ROOT / "captures" / "sessions" / "offline_*")))
    cmd = [sys.executable, str(ROOT / "tools" / "offline_session.py"), "--mock", "--yes", "--quick"]
    subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=600)
    new = sorted(set(glob.glob(str(ROOT / "captures" / "sessions" / "offline_*"))) - before)
    if not new:
        return "fail", "演练没有生成记录"
    data = json.loads((Path(new[-1]) / "session.json").read_text())
    steps = {k: v.get("status") for k, v in data["steps"].items()}
    bad = {k: s for k, s in steps.items() if s != "ok"}
    where = Path(new[-1]).relative_to(ROOT)
    if bad:
        return "fail", f"{bad}，看 {where}/report.md"
    return "ok", f"{len(steps)} 步全过（{', '.join(steps)}），记录 {where}"


def check_find():
    """找人偶三个阶段（tools/find.py --mock --yes）各跑一轮，都要到达。模拟器演练，不记进实验总表。"""
    res = []
    for stage in (1, 2, 3):
        cmd = [
            sys.executable,
            str(ROOT / "tools" / "find.py"),
            "--mock",
            "--yes",
            "--stage",
            str(stage),
            "--seconds",
            "120",
        ]
        out = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=300).stdout
        ok = "ARRIVED" in out.split("done:")[-1] if "done:" in out else False
        res.append((stage, ok))
        if not ok:
            tail = " | ".join(out.strip().splitlines()[-3:])
            return "fail", f"stage {stage} 没到达：{tail}"
    return "ok", "stage 1 / 2 / 3 都到达（模拟器）"


def start_firmware_build() -> subprocess.Popen | None:
    if not shutil.which("arduino-cli"):
        return None
    log = open(Path(tempfile.gettempdir()) / "ready_check_firmware.log", "w")  # noqa: SIM115
    return subprocess.Popen(
        [str(ROOT / "scripts" / "build_firmware.sh")],
        cwd=ROOT,
        stdout=log,
        stderr=subprocess.STDOUT,
    )


def finish_firmware_build(proc: subprocess.Popen | None):
    if proc is None:
        return "fail", "找不到 arduino-cli"
    proc.wait(timeout=600)
    text = (Path(tempfile.gettempdir()) / "ready_check_firmware.log").read_text()
    if proc.returncode != 0:
        return "fail", "编译失败：" + text.strip().splitlines()[-1]
    used = next((ln for ln in text.splitlines() if "program storage" in ln), "")
    return "ok", "固件 v3 离线编译通过" + (
        f"（{used.split('(')[1].split(')')[0]} Flash）" if "(" in used else ""
    )


def check_disk():
    free = shutil.disk_usage(ROOT).free / 2**30
    if free < 2:
        return "fail", f"只剩 {free:.1f} GB"
    return ("warn" if free < 10 else "ok"), f"剩 {free:.0f} GB（录画面每次测试约几百 MB）"


# ---------------- 现场（连上小车热点） ----------------
def check_route():
    from search_car.netcheck import route_interface

    iface = route_interface("192.168.4.1") or "?"
    if iface.startswith("utun"):
        return "fail", f"发往小车的流量走 {iface}（代理 TUN）"
    return "ok", f"发往小车走 {iface}"


def check_camera(host: str = "192.168.4.1", video: int = 81):
    """真拉一段视频、真做一次 WebSocket 握手（不发指令，车不会动）。光测端口不行：代理 TUN 会替任何地址接下连接。"""
    import requests
    import websocket

    s = requests.Session()
    s.trust_env = False
    try:
        with s.get(f"http://{host}:{video}/stream", stream=True, timeout=(3, 5)) as r:
            kind, head = r.headers.get("Content-Type", ""), b""
            for chunk in r.iter_content(1024):  # 分块推流：读到 JPEG 起始标记为止
                head += chunk
                if b"\xff\xd8" in head or len(head) > 65536:
                    break
    except requests.RequestException as exc:
        return "fail", f"拉不到视频（{type(exc).__name__}）"
    if "multipart" not in kind or b"\xff\xd8" not in head:
        return "fail", f"{host}:{video} 回的不是摄像头视频（{kind or '无类型'}）"
    try:
        websocket.create_connection(f"ws://{host}:2080/ws", timeout=3, http_no_proxy=[host]).close()
    except (OSError, websocket.WebSocketException) as exc:
        return "fail", f"视频通，控制通道握手失败（{type(exc).__name__}）"
    return "ok", "视频流有画面，控制通道握手成功"


def check_serial():
    ports = sorted(glob.glob("/dev/cu.wchusbserial*") + glob.glob("/dev/cu.usbserial*"))
    if not ports:
        return "warn", "没看到 USB 串口（只有烧录那一步需要：插上 USB 线再查）"
    return "ok", f"{ports[0]}（烧录时用 PORT={ports[0]}）"


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--car", action="store_true", help="到现场：查小车热点、代理、摄像头、USB 串口")
    ap.add_argument("--no-sandbox", action="store_true", help="不模拟断网（沙盒不可用时）")
    a = ap.parse_args()

    if (
        not a.car
        and not a.no_sandbox
        and os.environ.get(FLAG) != "1"
        and shutil.which("sandbox-exec")
    ):
        prof = Path(tempfile.gettempdir()) / "ready_check_offline.sb"
        prof.write_text(SANDBOX)
        env = {k: v for k, v in os.environ.items() if k not in PROXY_VARS}
        env[FLAG] = "1"
        argv = [
            "sandbox-exec",
            "-f",
            str(prof),
            sys.executable,
            str(Path(__file__).resolve()),
            *sys.argv[1:],
        ]
        os.execvpe("sandbox-exec", argv, env)

    sandboxed = os.environ.get(FLAG) == "1"
    c = Check()
    print(
        f"就绪自检 {time.strftime('%Y-%m-%d %H:%M')}，{'现场模式' if a.car else '出发前模式'}"
        f"{'，断网沙盒中（除本机外不能外连）' if sandboxed else ''}\n",
        flush=True,
    )
    if a.car:
        c.run("网络路由", check_route, "WiFi 连回 Yahboom_ESP32_WIFI（关掉常用 WiFi 的自动加入）再跑；连着热点还是 utun 才退出 FlClash")
        c.run(
            "摄像头 / 控制",
            check_camera,
            "WiFi 连 Yahboom_ESP32_WIFI；摄像头串口线插回 J19、电池开关打开、RGB 灯白色",
        )
        c.run("USB 串口", check_serial, "USB 线插电脑和 Uno")
    else:
        fw = start_firmware_build()  # 编译约 100 s，和其他检查并行
        c.run("Python 依赖", check_deps, "运行 ./scripts/setup.sh（需要网，出发前做）")
        c.run("检测模型", check_detectors, "models/yolo26n.pt 要在；看上面的报错")
        c.run("控制台 + 真检测器", check_console, "看 /tmp 里的 ready_check_console.log")
        c.run("方案 D 模拟演练", check_rehearsal, "看演练记录里的 error.txt")
        c.run(
            "找人偶三个阶段演练",
            check_find,
            "单独跑 tools/find.py --mock --yes --stage N 看哪里卡住",
        )
        c.run(
            "固件编译", lambda: finish_firmware_build(fw), "看 /tmp 里的 ready_check_firmware.log"
        )
        c.run("磁盘空间", check_disk, "清掉 captures/recordings 里的旧录像")
        if not sandboxed:
            c.add("warn", "断网模拟", "这次没在沙盒里跑：不能保证没网也行")

    verdict = "全部就绪 ✅" if not c.failed else f"{c.failed} 项没通过 ❌（按 → 后面的提示修）"
    print(f"\n{verdict}")
    if not a.car and not c.failed:
        print(
            "到现场：连 Yahboom_ESP32_WIFI（FlClash 开着没关系）→ tools/ready_check.py --car → tools/find.py --stage 1 --calibrate"
        )
    out = ROOT / "captures" / "ready"
    out.mkdir(parents=True, exist_ok=True)
    rec = out / time.strftime("ready_%Y%m%d_%H%M%S.txt")
    rec.write_text(
        f"mode={'car' if a.car else 'offline'} sandboxed={sandboxed}\n"
        + "\n".join(f"{lv}\t{n}\t{d}" for lv, n, d, _ in c.rows)
        + f"\n{verdict}\n"
    )
    print(f"记录：{rec.relative_to(ROOT)}")
    sys.exit(1 if c.failed else 0)


if __name__ == "__main__":
    main()
