"""四轮点动测试：每按一次回车，车往前转 0.5 s；q 退出。

    "/Users/wujiajun/Downloads/TLE- PD/.venv/bin/python" "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car/tools/wheel_test.py"
    ... wheel_test.py --motion backward --ms 300    # 换方向 / 时长
    ... wheel_test.py --mock                         # 不连车，用模拟器

先车轮架空。电脑连 Yahboom_ESP32_WIFI（FlClash 开着没关系）。Ctrl+C = 急停。
记录在 captures/sessions/wheels_<时间>/（每次点动一行 + 控制台完整日志）。
"""

# ruff: noqa: E501  命令行示例和中文说明不拆行
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from search_car.console_client import (  # noqa: E402
    ROOT,
    api,
    preflight,
    start_console,
    stop_console,
    wait_for_stream,
)

MOTIONS = ("forward", "backward", "left", "right", "rotate_left", "rotate_right")


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--motion", default="forward", choices=MOTIONS)
    ap.add_argument("--ms", type=int, default=500, help="每次点动多久（毫秒，最多 1000）")
    ap.add_argument("--mock", action="store_true", help="用模拟器")
    a = ap.parse_args()

    out = ROOT / "captures" / "sessions" / time.strftime("wheels_%Y%m%d_%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    if not a.mock:
        print("\n".join(preflight()))
    proc, base = start_console(
        out / "console_stdout.txt", "--detector", "none", "--log", mock=a.mock
    )
    log: list[dict] = []
    try:
        print("等控制台连上小车画面（最多 30 s）…", flush=True)
        if not wait_for_stream(base):
            raise SystemExit(f"控制台没画面：看 {out.relative_to(ROOT)}/console_stdout.txt")
        print(f"\n车轮架空。回车 = {a.motion} {a.ms} ms · q = 退出 · Ctrl+C = 急停")
        while input("> ").strip().lower() != "q":
            r = api(base, "/api/pulse", {"motion": a.motion, "ms": a.ms})
            time.sleep(a.ms / 1000 + 0.3)
            st = api(base, "/api/status")["control"]
            log.append(
                {
                    "at": time.strftime("%H:%M:%S"),
                    "motion": a.motion,
                    "ms": a.ms,
                    "ok": r.get("ok"),
                    "after": st.get("want"),
                }
            )
            print(f"  {'已发送' if r.get('ok') else f'被拒绝：{r}'} · 现在 {st.get('want')}")
            (out / "pulses.json").write_text(json.dumps(log, indent=2, ensure_ascii=False))
    except KeyboardInterrupt:
        print("\n急停")
    finally:
        try:
            api(base, "/api/estop", {})
        except OSError:
            pass
        stop_console(proc)  # 控制台收尾会再发一次停车
        print(f"记录：{out.relative_to(ROOT)}/（点动 {len(log)} 次）")


if __name__ == "__main__":
    main()
