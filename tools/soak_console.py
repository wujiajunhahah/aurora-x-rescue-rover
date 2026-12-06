"""浸泡测试：模拟器控制台上乱点 + 故障注入，查遥控 / 检索 / 避障的不变量。
逻辑在 src/search_car/soak.py。

    .venv/bin/python tools/soak_console.py --seconds 300          # 默认 5 分钟，随机种子
    .venv/bin/python tools/soak_console.py --seconds 60 --seed 7  # 复现某一次

全部不变量成立退出码 0，有违反退出码 1（违反的条目会打印出来）。不连真车。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from search_car import soak  # noqa: E402


def main() -> int:
    fmt = argparse.RawDescriptionHelpFormatter
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=fmt)
    ap.add_argument("--seconds", type=float, default=300, help="跑多久（秒），默认 300")
    ap.add_argument("--seed", type=int, default=None, help="随机种子（不填就随机，报告里会打印）")
    args = ap.parse_args()
    report = soak.run(args.seconds, args.seed)
    print(report.summary())
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
