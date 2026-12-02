"""复盘：把一轮的录像和运行记录对齐，看真实画面里到底发生了什么（不连车、不用网）。

    "/Users/wujiajun/Downloads/TLE- PD/.venv/bin/python" "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car/tools/replay.py"
    ... replay.py 3 5          # 实验总表第 3、5 行
    ... replay.py all          # 实验总表里还没复盘过的每一行
    ... replay.py captures/recordings/rec_20261130_175411.avi
    ... replay.py --no-detect  # 不离线重跑检测（快，只对齐记录）

不写参数 = 最新一段真车录像（模拟器录的自动跳过）。结果在 captures/replays/<录像名>/：
  summary.md    关键数字：几秒检到、离线重跑几秒认得出、跟丢几次、转了多少、指令有没有发不出去、
                每个地方扫过哪些方向（缺哪一段）；关键时刻表；全部事件
  keys.jpg      关键时刻拼图：每张标时间、阶段、舵机；绿框 = 当时控制台看到的，黄框 = 离线重跑看到的
  strip.jpg     整段等间隔总览
  timeline.png  阶段色带、转 / 走指令、置信度、框高、舵机方位和车头朝向（编号对应 keys.jpg）
  frames.csv    逐帧数据
逻辑在 src/search_car/replay.py。2026-12-01 起录像带同名 .times（每帧时间），对齐是精确的；老录像按文件时间估，误差约 ±1 s。
"""

# ruff: noqa: E501  命令行示例和中文说明不拆行
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from search_car import replay  # noqa: E402
from search_car.console_client import ROOT  # noqa: E402


def pick(what: list[str]) -> list[tuple[Path, dict | None]]:
    """参数 → [(录像, 实验总表那一行或 None)]。"""
    rows = replay.log_rows()
    out: list[tuple[Path, dict | None]] = []
    for a in what:
        if a == "all":
            out += [
                (replay.RECORDINGS / r["视频"], r)
                for r in rows
                if r.get("视频") and not (replay.OUT / Path(r["视频"]).stem / "summary.md").exists()
            ]
        elif a.isdigit():
            r = next((r for r in rows if r.get("#") == int(a)), None)
            if r is None or not r.get("视频"):
                raise SystemExit(f"实验总表第 {a} 行{'不存在' if r is None else '没有录像'}")
            out.append((replay.RECORDINGS / r["视频"], r))
        else:
            p = Path(a).expanduser()
            out.append((p if p.exists() else ROOT / a, None))
    if not what:
        v = replay.latest_real_video()
        if v is None:
            raise SystemExit("captures/recordings/ 里没有真车录像")
        out.append((v, None))
    return out


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "what", nargs="*", help="实验总表行号 / all / 录像路径；不写 = 最新一段真车录像"
    )
    ap.add_argument("--no-detect", action="store_true", help="不离线重跑检测（快）")
    a = ap.parse_args()
    todo = pick(a.what)
    if not todo and not replay.log_rows():
        print("实验总表还是空的（captures/experiments/LOG.md 没有行）：直接给录像路径，例如")
        print(
            "  replay.py captures/recordings/rec_20261202_100316.avi；不写参数 = 最新一段真车录像"
        )
    elif not todo:
        print("没有要复盘的（实验总表里的每一行都复盘过了）")
    for video, row in todo:
        if not video.exists():
            print(f"找不到录像 {video}")
            continue
        print(f"复盘 {video.name} …", flush=True)
        rp = replay.load(video, row)
        out = replay.write(rp, detect=not a.no_detect)
        for k, v in replay.numbers(rp):
            print(f"  {k}：{v}")
        print(
            f"  → {out.relative_to(ROOT)}/（summary.md · keys.jpg · strip.jpg · timeline.png · frames.csv）"
        )


if __name__ == "__main__":
    main()
