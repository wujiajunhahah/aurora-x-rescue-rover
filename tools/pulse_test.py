"""测控制链路：指令延迟/丢包，以及固件能不能按脉冲时长自己停车。先关掉控制台和 FlClash。

    ../.venv/bin/python tools/pulse_test.py            # 只测延迟：发 20 条「关灯」指令，车不动
    ../.venv/bin/python tools/pulse_test.py --pulse    # 再测脉冲：车轮必须架空！

脉冲测试：先关掉看门狗（$W0#），发一条 200 ms 的右转脉冲 $6,200,0,0#，2 秒内**不发停车**。
  - 轮子只转一下（约 0.2 s）→ 固件按时长停车，正常。
  - 轮子一直转到 2 秒后才停 → 固件没收到时长（摄像头转发时丢了），
    巡检只能靠电脑发停车，网络一卡车就多转。
最后一定会发停车并恢复看门狗。
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from search_car.link import WsLink  # noqa: E402
from search_car.server import route_warning  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ip", default="192.168.4.1")
    ap.add_argument("--pulse", action="store_true", help="测固件脉冲（车轮必须架空）")
    args = ap.parse_args()

    warn = route_warning(args.ip)
    if warn:
        sys.exit(f"!!! {warn}")
    link = WsLink(f"ws://{args.ip}:2080/ws")

    lat, fails = [], 0
    for _ in range(20):
        if link.send("$L0#"):
            lat.append(link.latency_ms)
        else:
            fails += 1
        time.sleep(0.1)
    if lat:
        print(
            f"latency median {statistics.median(lat):.0f} ms, max {max(lat):.0f} ms, "
            f"failed {fails}/20"
        )
    else:
        sys.exit(f"all 20 commands failed: {link.last_error}")

    if not args.pulse:
        return
    input("车轮架空了吗？按回车开始（Ctrl+C 取消）")
    try:
        link.send("$W0#")
        t0 = time.monotonic()
        link.send("$6,200,0,0#")
        print(
            f"pulse sent ({(time.monotonic() - t0) * 1000:.0f} ms). "
            "看轮子：转一下就停，还是一直转？"
        )
        time.sleep(2.0)
    finally:
        for _ in range(3):
            link.send("$7,0,0,0#")
        link.send("$W600#")
    print("stopped. 一直转到现在才停 = 固件没收到脉冲时长，请告诉我。")


if __name__ == "__main__":
    main()
