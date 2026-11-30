"""一键离线真车测试：方案 D（超声波避障 + 虚拟墙 + 卡住兜底，docs/NAVIGATION_PLAN.md §12）。

    cd "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car"
    ../.venv/bin/python tools/offline_session.py                 # 方案 D 全套（每步开始前会问）
    ../.venv/bin/python tools/offline_session.py --steps lifted,avoid   # 只跑这几步
    ../.venv/bin/python tools/offline_session.py --mock --yes --quick   # 模拟器演练全流程

不需要外网。电脑连 Yahboom_ESP32_WIFI，先退出 FlClash（TUN 会截获小车流量）。
每一步开始前会说明要怎么摆、确认安全：回车 = 开始，s = 跳过，q = 结束整个会话。
任何时候 Ctrl+C = 急停；之后会问要不要继续下一步。中途断电、出错也不丢：每步做完就写盘。

默认步骤（方案 D）：
  env       环境：代码版本、配置、网络路由                              （车不动）
  firmware  烧录固件 v3 + 用 USB 读车底红外：地毯 vs 胶带对比度          （拔摄像头线、车轮架空）
  lifted    架空试巡航：车轮该往前转；发「卡住」后该后退再转向           （车轮架空）
  avoid     超声波避障 × 3：纸箱挡在前面，看它是否停下、转向空的一边
  tape      虚拟墙 × 3：车头朝胶带，看它是否压线就后退、转回框里
  search    3×3 m 找人偶 × 5：巡航 → 看到人偶 → 巡检对准靠近停车；画面不动就让固件避障
  patrol    基线：旧巡检在空地找人偶 × 1                             （对照）
旧的导航计划阶段 1~5（深度感知站点式，先搁置）仍可用 --steps 选：
  depth capture motion brake straight walk station mission

记录都在 captures/sessions/offline_<时间>/：
  report.md       人看的报告（每步的表格、验收判定、你的备注）
  session.json    全部数据（机器读）；每一步做完就更新
  NN_<步骤>/      每步自己的文件：step.json、画面（frames/）、事件、红外读数
  console/        控制台的完整运行记录（每条指令、日志）
"""

# ruff: noqa: E501  中文长句不拆行，读起来更清楚
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")  # 不联网：模型只从本机缓存加载
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from offline.catalog import DEFAULT_STEPS, TITLES, WALL_DELTA_DEFAULT  # noqa: E402
from offline.session import Quit, Session  # noqa: E402
from offline.steps_common import step_env, step_patrol  # noqa: E402
from offline.steps_d import (  # noqa: E402
    step_avoid,
    step_demo,
    step_firmware,
    step_lifted,
    step_search,
    step_tape,
)
from offline.steps_nav import (  # noqa: E402
    step_brake,
    step_capture,
    step_depth,
    step_mission,
    step_motion,
    step_station,
    step_straight,
    step_walk,
)

from search_car.console_client import ROOT  # noqa: E402

RUNNERS = {
    "env": step_env,
    "firmware": step_firmware,
    "lifted": step_lifted,
    "avoid": step_avoid,
    "tape": step_tape,
    "search": step_search,
    "depth": step_depth,
    "capture": step_capture,
    "motion": step_motion,
    "brake": step_brake,
    "straight": step_straight,
    "walk": step_walk,
    "station": step_station,
    "mission": step_mission,
    "patrol": step_patrol,
    "demo": step_demo,
}


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--steps", default=DEFAULT_STEPS, help=f"逗号分隔，默认 {DEFAULT_STEPS}")
    ap.add_argument("--mock", action="store_true", help="用模拟器演练")
    ap.add_argument("--yes", action="store_true", help="不提问，用演练值（只配合 --mock 用）")
    ap.add_argument("--quick", action="store_true", help="缩短导航时长、每项只测 1 次（演练用）")
    ap.add_argument("--trials-brake", type=int, default=3)
    ap.add_argument("--trials-straight", type=int, default=3)
    ap.add_argument("--trials-walk", type=int, default=3)
    ap.add_argument("--trials-mission", type=int, default=5)
    ap.add_argument("--trials-avoid", type=int, default=3)
    ap.add_argument("--trials-tape", type=int, default=3)
    ap.add_argument("--trials-search", type=int, default=5)
    ap.add_argument(
        "--leg", type=float, default=0, help="直线巡航约多少米就掉头再偏 45°（0 = 不掉头）"
    )
    ap.add_argument(
        "--wall",
        type=int,
        default=WALL_DELTA_DEFAULT,
        help="虚拟墙灵敏度；0 = 关闭（不贴胶带时用）",
    )
    a = ap.parse_args()
    if a.yes and not a.mock:
        raise SystemExit("--yes 只能配合 --mock：真车每一步都要人确认安全、输入实测值")
    if a.quick:
        a.trials_brake = a.trials_straight = a.trials_walk = a.trials_mission = 1
        a.trials_avoid = a.trials_tape = a.trials_search = 1
    names = [x.strip() for x in a.steps.split(",") if x.strip()]
    unknown = [x for x in names if x not in RUNNERS]
    if unknown:
        raise SystemExit(f"不认识的步骤 {unknown}，可选：{list(RUNNERS)}")
    if "env" not in names:
        names.insert(0, "env")  # 环境记录永远要

    out = ROOT / "captures" / "sessions" / time.strftime("offline_%Y%m%d_%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    s = Session(out, a)
    s.names = names
    s.save()
    print(f"记录在 {out.relative_to(ROOT)}/（每步做完就写盘）")
    try:
        for i, name in enumerate(names):
            d = out / f"{i:02d}_{name}"
            d.mkdir(exist_ok=True)
            title = TITLES[name]
            print(f"\n{'=' * 60}\n[{i}/{len(names) - 1}] {title}", flush=True)
            st = {
                "status": "running",
                "dir": str(d.relative_to(ROOT)),
                "started": time.strftime("%H:%M:%S"),
            }
            s.data["steps"][name] = st
            s.save()
            t0 = time.monotonic()
            try:
                res = RUNNERS[name](s, d)
                st["status"] = res.pop("status", "ok") if isinstance(res, dict) else "ok"
                st["result"] = res
            except KeyboardInterrupt:
                s.estop()
                st["status"] = "interrupted"
                print("\n  Ctrl+C：已急停")
                if (
                    name == "env"
                    or a.yes
                    or not input("  继续下一步？[y/N]：").strip().lower().startswith("y")
                ):
                    raise Quit from None
            except Quit:
                st["status"] = "quit"
                raise
            except (Exception, SystemExit) as exc:  # noqa: BLE001  一步出错不影响后面
                s.estop()
                st["status"] = "failed"
                st["error"] = "".join(traceback.format_exception(exc))
                (d / "error.txt").write_text(st["error"])
                print(f"\n  这一步出错（已急停，记录在 {d.name}/error.txt）：{exc}")
                if name == "env":
                    raise Quit from None  # 网络 / 模型都不行，后面没法测
            finally:
                st["seconds"] = round(time.monotonic() - t0, 1)
                (d / "step.json").write_text(
                    json.dumps(st, indent=2, ensure_ascii=False, default=str)
                )
                s.save()
    except Quit:
        print("\n结束会话")
    finally:
        s.estop()
        s.stop_console()
        s.data["ended"] = time.strftime("%Y-%m-%d %H:%M:%S")
        s.save()
        print(f"\n报告：{(out / 'report.md').relative_to(ROOT)}")
        print("回到有网的地方，告诉 Claude「测完了」，它会读这个文件夹。")


if __name__ == "__main__":
    main()
