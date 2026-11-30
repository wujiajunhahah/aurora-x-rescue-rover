"""演示：巡航避障 + 找人偶，轮数不限（回车开下一轮，q 结束）。

    "/Users/wujiajun/Downloads/TLE- PD/.venv/bin/python" "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car/tools/demo.py"
    ... demo.py --wall 150     # 贴了胶带框时打开虚拟墙（默认 0 = 关）
    ... demo.py --mock --yes   # 模拟器演练一轮

一轮：车巡航（超声波避障，画面 1.5 s 不动就让固件避障）→ 看到人偶 → 停巡航、对准、靠近、停车。
电脑连 Yahboom_ESP32_WIFI，先退出 FlClash。Ctrl+C = 急停。
记录在 captures/sessions/offline_<时间>/（report.md、每轮的画面和事件、控制台日志），和离线测试同一套。
就是 offline_session.py --steps demo --wall 0 的简写。
"""

# ruff: noqa: E501  命令行示例和中文说明不拆行
from __future__ import annotations

import runpy
import sys
from pathlib import Path

args = sys.argv[1:]
if "--wall" not in args:
    args += ["--wall", "0"]  # 默认不贴胶带
if "--leg" not in args:
    args += ["--leg", "3"]  # 直线约 3 m 掉头再偏 45°，把范围控制在 3 m 左右
sys.argv = ["offline_session.py", "--steps", "demo", *args]
runpy.run_path(str(Path(__file__).resolve().parent / "offline_session.py"), run_name="__main__")
