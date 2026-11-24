"""Preview the car's MJPEG feed with the mounted camera's orientation corrected."""

import argparse

import cv2

STREAM_URL = "http://192.168.4.1:81/stream"
WINDOW = "Car camera - Q / Esc to quit"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-flip", action="store_true", help="Show the original camera feed.")
    args = parser.parse_args()

    capture = cv2.VideoCapture(
        STREAM_URL,
        cv2.CAP_FFMPEG,
        [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 5000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 5000],
    )
    try:
        if not capture.isOpened():
            print("无法连接小车摄像头，请检查小车电源和 Wi-Fi 连接。", flush=True)
            return 1

        first_frame = True
        while True:
            ok, frame = capture.read()
            if not ok:
                print("读不到小车画面，视频流可能已中断。", flush=True)
                return 1

            frame_for_display = frame if args.no_flip else cv2.flip(frame, -1)
            cv2.imshow(WINDOW, frame_for_display)
            key = cv2.waitKey(1) & 0xFF
            if first_frame:
                height, width = frame.shape[:2]
                orientation = "原始画面" if args.no_flip else "已校正上下和左右方向"
                print(f"已显示小车画面（{width}×{height}，{orientation}）。", flush=True)
                first_frame = False
            if key in (27, ord("q"), ord("Q")):
                return 0
            if cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                return 0
    except KeyboardInterrupt:
        return 0
    finally:
        capture.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    raise SystemExit(main())
