"""办公室模拟器里评测全屋搜索：成功率、用时、碰撞（改导航前后跑一遍对比）。

../.venv/bin/python tools/nav_eval.py                 # 20 个随机布局
../.venv/bin/python tools/nav_eval.py --n 50 --detect 3.0 --leg-seen 0.9 --scan-s 8
"""

from __future__ import annotations

import argparse
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from search_car.nav.area import Area  # noqa: E402
from search_car.nav.grid import GridConfig  # noqa: E402
from search_car.nav.mission import Mission, MissionConfig  # noqa: E402
from search_car.nav.sim import SEE, OfficeSim, SimConfig  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20, help="随机布局个数")
    ap.add_argument("--budget-min", type=float, default=30)
    ap.add_argument("--detect", type=float, default=1.5, help="能看到目标的最远距离（米）")
    ap.add_argument("--leg-seen", type=float, default=SEE["leg"], help="细桌腿每眼看见的概率")
    ap.add_argument("--scan-s", type=float, default=15.0, help="站点扫一圈用时")
    ap.add_argument(
        "--area", default="circle:3", help="搜索范围 circle:<半径> / square:<边长> / none"
    )
    a = ap.parse_args()

    see = dict(SEE, leg=a.leg_seen)
    rows = []
    for seed in range(a.n):
        area = None if a.area == "none" else Area.parse(a.area)
        sim = OfficeSim(seed, SimConfig(detect_m=a.detect, see=see, scan_s=a.scan_s), area=area)
        grid = GridConfig(detect_range_m=a.detect)
        cfg = MissionConfig(budget_s=a.budget_min * 60, grid=grid, area=area)
        r = Mission(sim, cfg).run()
        rows.append((r.found, r.seconds, sim.collisions, r.stations))
        mark = (
            f"found {r.seconds / 60:5.1f} min"
            if r.found
            else ("covered, missed " if r.covered else "not found       ")
        )
        print(f"  layout {seed:3d}: {mark}  stations {r.stations:3d}  bumps {sim.collisions}")
    found = [t for ok, t, _, _ in rows if ok]
    bumps = statistics.mean(c for _, _, c, _ in rows)
    med = f"{statistics.median(found) / 60:.1f} min" if found else "-"
    head = f"found {len(found)}/{a.n} within {a.budget_min:.0f} min"
    print(f"\n{head} · median {med} · bumps/run {bumps:.2f}")


if __name__ == "__main__":
    main()
