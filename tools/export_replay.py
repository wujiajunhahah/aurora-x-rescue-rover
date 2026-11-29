"""把避障巡航模拟（``nav/cruise.py``）导出成 3D 回放页 ``tools/viz3d/`` 读的 JSON。

../.venv/bin/python tools/export_replay.py                  # 布局 0~19 × 方案 A/B/C/D
../.venv/bin/python tools/export_replay.py --n 5 --schemes D --out /tmp/replay.json

坐标：米，y 朝上（房间 10 m × 10 m）；heading 度，0 = +y、顺时针为正。
默认写到 tools/viz3d/data/replay.json（data/ 不进仓库），然后用本地服务打开 tools/viz3d/。
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from search_car.nav.area import Area  # noqa: E402
from search_car.nav.cruise import CruiseConfig, CruiseResult, run_layout  # noqa: E402
from search_car.nav.sim import ROBOT_R, Box, OfficeSim, SimConfig  # noqa: E402

AREA = Area("square", 3.0)
SCHEMES = {
    "A": ("只靠超声波", CruiseConfig()),
    "B": ("超声波 + 卡住兜底", CruiseConfig(stall_avoid_s=1.5)),
    "C": ("超声波 + 卡住兜底 + 推算围栏", CruiseConfig(stall_avoid_s=1.5, fence=AREA)),
    "D": ("推荐：超声波 + 虚拟墙 + 卡住兜底", CruiseConfig(tape=AREA, stall_avoid_s=1.5)),
}
# 事件文字（cruise.py 里的英文日志）→ 类别，回放页按类别上色、翻译
EVENT_KINDS = (
    ("sees the target", "found"),
    ("sees the tape", "tape"),
    ("picture frozen", "stall"),
    ("stuck", "stuck"),
    ("bumped", "bump"),
    ("at the fence", "fence"),
    ("blocked both ways", "avoid"),
    ("obstacle ahead", "avoid"),
)


def _r(v: float, n: int = 3) -> float:
    return round(v, n)


def _obstacle(o) -> list:
    if isinstance(o, Box):
        return ["b", o.kind, _r(o.x0), _r(o.y0), _r(o.x1), _r(o.y1)]
    return ["d", o.kind, _r(o.x), _r(o.y), _r(o.r)]


def _desks(obs: list) -> list:
    """桌面（只用来画）：office() 每张桌按顺序放 4 条腿，连续 4 条腿围成的矩形就是一张桌。"""
    desks, run = [], []
    for o in obs:
        run = run + [o] if o.kind == "leg" else []
        if len(run) == 4:
            desks.append(
                [
                    _r(min(b.x0 for b in run)),
                    _r(min(b.y0 for b in run)),
                    _r(max(b.x1 for b in run)),
                    _r(max(b.y1 for b in run)),
                ]
            )
            run = []
    return desks


def _event_kind(msg: str) -> str:
    return next((k for key, k in EVENT_KINDS if key in msg), "info")


def _max_outside(sim: OfficeSim, track: list) -> float:
    """离开以起点为中心的 3×3 m 范围最远多少（A/B 不管范围，仿真里不算，这里按轨迹补算）。"""
    half = AREA.size_m / 2
    out = 0.0
    for _, x, y, _ in track:
        rx, ry = sim.to_start_frame(x, y)
        out = max(out, max(abs(rx), abs(ry)) - half)
    return out


def _run(sim: OfficeSim, res: CruiseResult) -> dict:
    track = res.track
    return {
        "found_s": res.found_s,
        "stuck_s": res.stuck_s,
        "end_s": track[-1][0] if track else 0.0,
        "collisions": res.collisions,
        "avoids": res.avoids,
        "tape_hits": res.tape_hits,
        "tape_missed": res.tape_missed,
        "fence_turns": res.fence_turns,
        "max_outside_m": _r(_max_outside(sim, track), 2),
        # 扁平数组 [t, x, y, h, t, x, y, h, ...]，省一半体积
        "track": [v for p in track for v in p],
        "events": [[t, _event_kind(m), m] for t, m in res.events],
    }


def export(seeds: list[int], schemes: str) -> dict:
    layouts, runs = [], {}
    for seed in seeds:
        sim_ref = None
        runs[seed] = {}
        for key in schemes:
            sim, res = run_layout(seed, SCHEMES[key][1], AREA)
            sim_ref = sim_ref or sim
            runs[seed][key] = _run(sim, res)
        sx, sy, sh = sim_ref.start
        t = sim_ref.target
        layouts.append(
            {
                "seed": seed,
                "obs": [_obstacle(o) for o in sim_ref.obs],
                "desks": _desks(sim_ref.obs),
                "start": [_r(sx), _r(sy), _r(sh, 1)],
                "target": [_r(t.x), _r(t.y), _r(t.r)],
            }
        )
    sim_cfg, cfg = SimConfig(), CruiseConfig()
    return {
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "room_m": sim_cfg.room,
        "area": {"kind": AREA.kind, "size_m": AREA.size_m},
        "robot_r_m": ROBOT_R,
        "camera": {"fov_deg": sim_cfg.fov_deg, "detect_m": sim_cfg.detect_m},
        "sonar": {
            "cone_deg": cfg.sonar_cone_deg,
            "max_m": cfg.sonar_max_m,
            "avoid_cm": cfg.avoid_cm,
        },
        "budget_s": cfg.budget_s,
        "schemes": {
            k: {"label": label, "cfg": _cfg_dict(c)}
            for k, (label, c) in SCHEMES.items()
            if k in schemes
        },
        "layouts": layouts,
        "runs": runs,
    }


def _cfg_dict(c: CruiseConfig) -> dict:
    """只留和默认值不一样的参数（方案说明用）。"""
    base = asdict(CruiseConfig())
    return {k: v for k, v in asdict(c).items() if v != base[k]}


def _summary(data: dict) -> None:
    for key in data["schemes"]:
        rs = [data["runs"][s][key] for s in data["runs"]]
        found = [r["found_s"] for r in rs if r["found_s"] is not None]
        med = f"中位 {statistics.median(found):.0f} s" if found else "—"
        stuck = sum(r["stuck_s"] is not None for r in rs)
        out = max(r["max_outside_m"] for r in rs)
        print(f"  {key}: 找到 {len(found)}/{len(rs)}（{med}），卡住 {stuck}，最远出界 {out:.2f} m")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--n", type=int, default=20, help="布局个数（seed 0..n-1）")
    ap.add_argument("--seeds", help="指定 seed，逗号分隔（覆盖 --n）")
    ap.add_argument("--schemes", default="ABCD", help="要导出的方案，如 ABCD / D")
    ap.add_argument("--out", type=Path, default=ROOT / "tools/viz3d/data/replay.json")
    a = ap.parse_args()

    schemes = "".join(k for k in a.schemes.upper() if k in SCHEMES)
    if not schemes:
        ap.error(f"--schemes 要在 {''.join(SCHEMES)} 里选")
    seeds = [int(s) for s in a.seeds.split(",")] if a.seeds else list(range(a.n))
    t0 = time.time()
    data = export(seeds, schemes)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    size = a.out.stat().st_size / 1e6
    took = time.time() - t0
    print(f"{len(seeds)} 个布局 × {len(schemes)} 个方案 → {a.out}（{size:.1f} MB，{took:.1f} s）")
    _summary(data)


if __name__ == "__main__":
    main()
