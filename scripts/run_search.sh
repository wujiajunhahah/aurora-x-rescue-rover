#!/bin/bash
# 避障搜索控制台：网页上按按钮开始 / 停止，实时看状态（逻辑在 src/search_car/roam.py）。
#   ./scripts/run_search.sh                 # 真车，找装膜人偶
#   ./scripts/run_search.sh --mock          # 模拟器
# 打开终端里打印的地址 → 自动模式 → 「Start avoid & search」。每轮自动录像、记进 captures/experiments/LOG.md。
cd "$(dirname "$0")/.." || exit 1
exec ./scripts/run_console.sh --target mannequin-v5 "$@"  # 和 src/search_car/targets.py 的 DEMO_TARGET 一致
