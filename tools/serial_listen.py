"""只读串口监听：打印 Uno 发出的内容，绝不向小车写任何数据。

    .venv/bin/python tools/serial_listen.py /dev/cu.wchusbserial2140 --seconds 10

注意：打开串口时 USB 转串口芯片会拉一下 DTR，Uno 会重启一次（不会让车动，舵机会回到 90°）。
摄像头串口线接着时，这里看到的只是 Uno 发给摄像头的数据；摄像头发给 Uno 的数据电脑看不到。
"""

import argparse
import sys
import time

import serial


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("port")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--seconds", type=float, default=10)
    args = ap.parse_args()

    ser = serial.Serial()
    ser.port, ser.baudrate, ser.timeout = args.port, args.baud, 0.2
    ser.dtr = False  # 尽量不触发重启（macOS 上不一定有效）
    ser.open()
    print(f"listening {args.port} @ {args.baud} for {args.seconds:.0f}s (read-only)")
    t0, total, buf = time.time(), 0, b""
    try:
        while time.time() - t0 < args.seconds:
            chunk = ser.read(256)
            if not chunk:
                continue
            total += len(chunk)
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                print(f"[{time.time() - t0:5.1f}s] {line.decode('utf8', 'replace').rstrip()}")
    finally:
        ser.close()
    if buf:
        print(f"[tail] {buf!r}")
    print(f"done: {total} bytes received")
    sys.exit(0)


if __name__ == "__main__":
    main()
