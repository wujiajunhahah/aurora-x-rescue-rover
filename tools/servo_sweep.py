"""经 USB 串口让摄像头舵机来回扫，检查舵机是否正常。只发舵机指令（$Bxxx#），不发运动和声音指令。

    .venv/bin/python tools/servo_sweep.py /dev/cu.wchusbserial2140 --seconds 60

前提：拔掉摄像头串口线（否则 Uno 收不到 USB 指令）、打开电池开关（舵机靠电池供电）。
打开串口会让 Uno 重启，开机初始化约 6 秒，之后才开始扫。结束时回到 90°。
"""

import argparse
import time

import serial


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("port")
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--step", type=int, default=10, help="每步角度")
    ap.add_argument("--dwell", type=float, default=0.25, help="每步停留秒数")
    args = ap.parse_args()

    angles = list(range(35, 146, args.step)) + list(range(145, 34, -args.step))
    with serial.Serial(args.port, 115200, timeout=0.1) as ser:
        print("waiting for Uno setup (~6 s)", flush=True)
        time.sleep(6.5)
        t0, n = time.time(), 0
        try:
            while time.time() - t0 < args.seconds:
                for a in angles:
                    ser.write(f"$B{a:03d}#".encode())
                    ser.flush()
                    n += 1
                    time.sleep(args.dwell)
                print(f"{time.time() - t0:4.0f}s sweep ({n} servo cmds)", flush=True)
        finally:
            ser.write(b"$B090#")
            ser.flush()
    print("done, back to 90")


if __name__ == "__main__":
    main()
