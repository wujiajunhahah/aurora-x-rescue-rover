"""报告：按 NAVIGATION_PLAN 写好的验收标准判定，渲染 report.md（只读 session.json 的数据，不碰硬件）。"""

# ruff: noqa: E501  中文长句不拆行，读起来更清楚
from __future__ import annotations

import math
import statistics

from .catalog import STEPS


def verdict(name: str, r: dict) -> str:
    """按 NAVIGATION_PLAN 第 5 节写好的验收标准判一下（— = 数据不够）。"""
    rows = r.get("rows") or []
    yes = lambda v: str(v or "").lower().startswith("y")  # noqa: E731
    if name == "firmware" and "contrast" in r:
        return f"{'红外分得清' if r.get('verdict') == 'ok' else '红外分不清，换胶带'}（对比度 {r['contrast']}）"
    if name == "lifted" and "forward" in r:
        ok = yes(r["forward"]) and yes(r["avoid_sequence"]) and yes(r["stopped_after"])
        return "通过" if ok else "不通过"
    if name == "avoid" and rows:
        ok = sum(yes(x["stopped_before_box"]) and x["went"] == x["open_side"] for x in rows)
        return f"{'通过' if ok == len(rows) else '不通过'}（{ok}/{len(rows)} 停住并转向空的一边）"
    if name == "tape" and rows:
        ok = sum(yes(x["stopped_at_tape"]) and yes(x["back_inside"]) for x in rows)
        return f"{'通过' if ok == len(rows) else '不通过'}（{ok}/{len(rows)} 压线后转回框里）"
    if name == "demo" and rows:
        hit = sum(yes(x["really_arrived"]) for x in rows)
        return f"{hit}/{len(rows)} 轮真到达人偶前"
    if name == "search" and rows:
        hit = sum(yes(x["really_arrived"]) for x in rows)
        bumps = sum(x.get("bumps_seen") or 0 for x in rows)
        need = math.ceil(len(rows) * 0.7)
        return f"{'通过' if hit >= need and bumps == 0 else '不通过'}（{hit}/{len(rows)} 真到达，碰 {bumps:g} 次）"
    if name in ("brake", "straight") and len(rows) < 2:
        return "—（至少测 2 次才看得出可重复性）"
    if name == "brake" and "gap_spread_cm" in r:
        return "通过" if r["gap_spread_cm"] < 5 and r["gap_mean_cm"] > 0 else "不通过"
    if name == "straight" and "drift_spread_deg" in r:
        return "通过" if r["drift_spread_deg"] < 5 else "不通过"
    if name == "walk" and rows:
        far = sum((x.get("actual_m") or 0) >= 150 for x in rows)
        bumps = sum(x.get("bumps_seen") or 0 for x in rows)
        return f"{'通过' if bumps == 0 and far >= len(rows) * 7 / 9 else '不通过'}（{far}/{len(rows)} 走出 1.5 m，碰 {bumps:g} 次）"
    if name == "station" and rows:
        x = rows[0]
        ok = not x.get("bumps_seen") and not str(x.get("looping", "")).lower().startswith("y")
        return "通过" if ok else "不通过"
    if name == "mission" and rows:
        hit = sum(
            bool(x["found"]) and str(x.get("really_arrived", "")).lower().startswith("y")
            for x in rows
        )
        bumps = sum(x.get("bumps_seen") or 0 for x in rows)
        need = math.ceil(len(rows) * 0.7)
        return f"{'通过' if hit >= need and bumps == 0 else '不通过'}（{hit}/{len(rows)} 真到达，碰 {bumps:g} 次）"
    if name == "depth" and r.get("rows"):
        errs = [abs(x["est_m"] - x["true_m"]) for x in r["rows"]]
        return f"平均误差 {statistics.mean(errs) * 100:.0f} cm（参考：< 10 cm 可直接用）"
    return "—"


def table(rows: list[dict], cols: list[str]) -> list[str]:
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        out.append("| " + " | ".join(str(r.get(c, "")) for c in cols) + " |")
    return out


def render_report(data: dict) -> str:
    L = [f"# 离线全测报告 {data['started']}", ""]
    if data.get("mock"):
        L += ["> **模拟器演练**：输入的测量值都是演练值，不是实测。", ""]
    L += ["| 步骤 | 状态 | 用时 | 验收 |", "|---|---|---|---|"]
    titles = dict((k, t) for k, t, _ in STEPS)
    for name, st in data["steps"].items():
        L.append(
            f"| {titles.get(name, name)} | {st.get('status')} | {st.get('seconds', '')} s "
            f"| {verdict(name, st.get('result') or {}) if st.get('status') == 'ok' else '—'} |"
        )
    L.append("")
    for c in data.get("console", []):
        L.append(
            f"- 控制台 {c['at']}：视频 {c['video_fps']} fps，链路 {c['link_latency_ms']} ms，"
            f"检测器 {c['detector']}，运行记录 {c['run_dir']}"
        )
    for name, st in data["steps"].items():
        r = st.get("result") or {}
        L += [
            "",
            f"## {titles.get(name, name)}",
            f"状态 {st.get('status')} · 文件夹 `{st.get('dir')}`",
        ]
        if st.get("error"):
            L += ["", "```", st["error"][-1500:], "```"]
        if name == "env":
            g = r.get("git", {})
            L.append(
                f"- 代码 {g.get('branch')} @ {str(g.get('commit'))[:8]}，未提交 {len(g.get('dirty_files', []))} 个文件"
            )
            L.append(
                f"- 网络 {r.get('network')}"
                + (
                    f"；深度模型离线加载 {r['depth_model_load_s']} s"
                    if r.get("depth_model_load_s")
                    else ""
                )
            )
        elif name == "depth":
            L += table(
                [
                    {
                        **x,
                        "true_cm": round(x["true_m"] * 100),
                        "est_cm": round(x["est_m"] * 100),
                        "err_cm": round((x["est_m"] - x["true_m"]) * 100),
                    }
                    for x in r.get("rows", [])
                ],
                ["true_cm", "est_cm", "err_cm", "row"],
            )
            if r.get("fit"):
                v0, h = r["fit"]
                L.append(
                    f"\n拟合：地平线行 v₀ = {v0:.1f}（默认 120），等效摄像头高 h = {h * 100:.1f} cm（默认 10）"
                )
        elif name == "firmware":
            L.append(
                f"- 烧录 {r.get('upload')}；红外 地毯 {r.get('floor')} · 胶带 {r.get('tape')} · 对比度 {r.get('contrast')} → 虚拟墙灵敏度 {r.get('wall_delta')}"
            )
        elif name == "lifted":
            L.append(
                f"- 轮子往前转 {r.get('forward')} · 卡住后后退+转向 {r.get('avoid_sequence')} · 停车后轮子停 {r.get('stopped_after')}"
            )
        elif name == "avoid":
            L += table(
                r.get("rows", []),
                [
                    "trial",
                    "open_side",
                    "stopped_before_box",
                    "went",
                    "bumps_seen",
                    "avoid_requests",
                    "seconds",
                    "note",
                ],
            )
        elif name == "tape":
            L += table(
                r.get("rows", []),
                [
                    "trial",
                    "angle",
                    "stopped_at_tape",
                    "back_inside",
                    "crossed_cm",
                    "seconds",
                    "note",
                ],
            )
        elif name == "search":
            L += table(
                r.get("rows", []),
                [
                    "trial",
                    "hidden",
                    "found_s",
                    "patrol",
                    "really_arrived",
                    "seconds",
                    "avoid_requests",
                    "bumps_seen",
                    "left_area",
                    "note",
                ],
            )
        elif name == "demo":
            L += table(
                r.get("rows", []),
                [
                    "trial",
                    "found_s",
                    "patrol",
                    "really_arrived",
                    "seconds",
                    "avoid_requests",
                    "leg_turns",
                    "bumps_seen",
                    "video",
                    "note",
                ],
            )
        elif name == "capture":
            L.append(f"- {r.get('shots')} 张，{r.get('turns')} 个朝向")
        elif name == "motion":
            L.append(
                f"- 转动拟合 {r.get('rotation_fit')}；链路 {r.get('link_latency_ms')} ms；视频 {r.get('video_fps')} fps"
            )
        elif name == "brake":
            L += table(r.get("rows", []), ["trial", "gap_cm", "note"])
            if "gap_mean_cm" in r:
                L.append(
                    f"\n固件 {r['firmware_stop_cm']} cm 刹车 → 平均停在 {r['gap_mean_cm']} cm（散布 {r['gap_spread_cm']} cm），多走 {r['overshoot_cm']} cm，总延迟上限约 {r['latency_upper_s']} s"
                )
        elif name == "straight":
            L += table(r.get("rows", []), ["trial", "forward_cm", "lateral_cm", "yaw_deg"])
            if "m_per_s" in r:
                L.append(
                    f"\n速度指令 75 实测 {r['m_per_s']} m/s（代码里用 0.17）；偏航 {r['drift_deg_per_m']}°/m，{len(r['rows'])} 次散布 {r['drift_spread_deg']}°"
                )
        elif name in ("walk", "station", "mission"):
            cols = {
                "walk": [
                    "trial",
                    "layout",
                    "travelled_m",
                    "actual_m",
                    "blocked_stops",
                    "bumps_seen",
                    "seconds",
                    "frames",
                    "note",
                ],
                "station": [
                    "stations",
                    "travelled_m",
                    "covered",
                    "blocked_stops",
                    "bumps_seen",
                    "looping",
                    "left_area",
                    "end_sigma_m",
                    "seconds",
                    "note",
                ],
                "mission": [
                    "trial",
                    "hidden",
                    "found",
                    "really_arrived",
                    "seconds",
                    "stations",
                    "blocked_stops",
                    "bumps_seen",
                    "note",
                ],
            }[name]
            L += table(r.get("rows", []), cols)
        elif name == "patrol":
            L.append(f"- 结果 {r.get('search')}；完整记录 `{r.get('session_dir')}`")
    L += [
        "",
        "## 没覆盖",
        "- 阶段 0（超声波读数回传电脑）：要改固件并上传，需要人在场确认，不在离线脚本里。",
        "",
    ]
    return "\n".join(L)
