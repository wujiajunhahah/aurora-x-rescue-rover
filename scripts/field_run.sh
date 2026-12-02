#!/bin/bash
# 现场一条命令：跑演示（或别的工具），同时每秒记录网络状态，事后 Claude 能还原发生了什么。
#   ./scripts/field_run.sh                 # 演示 demo.py（= find.py --stage 3）
#   ./scripts/field_run.sh find.py --stage 1   # 找人偶，原地找
#   ./scripts/field_run.sh wheel_test.py   # 四轮点动
#   ./scripts/field_run.sh demo.py --wall 150
# 记录：captures/field/<时间>/  terminal.txt（终端全部输出） net.txt（每秒：FlClash、WiFi IP、路由、控制台）
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# Python：先用仓库里的 .venv（scripts/setup.sh 装在这里），没有再用上一层的（吴嘉俊电脑上的放法）
PY="$ROOT/.venv/bin/python"; [ -x "$PY" ] || PY="$ROOT/../.venv/bin/python"
TOOL="${1:-demo.py}"; shift 2>/dev/null || true
OUT="$ROOT/captures/field/$(date +%Y%m%d_%H%M%S)"
mkdir -p "$OUT"

net() {  # 一行网络快照
  printf '%s flclash=%s ip=%s route=%s consoles=%s\n' "$(date +%H:%M:%S)" \
    "$(pgrep FlClash | tr '\n' ',' | sed 's/,$//')" \
    "$(ifconfig en0 2>/dev/null | awk '/inet /{print $2}')" \
    "$(route -n get 192.168.4.1 2>/dev/null | awk '/interface/{print $2}')" \
    "$(pgrep -f search_car.server | tr '\n' ',' | sed 's/,$//')"
}

echo "开始前：$(net)" | tee "$OUT/net.txt"
( while true; do net >> "$OUT/net.txt"; sleep 1; done ) &
MON=$!
trap 'kill $MON 2>/dev/null' EXIT

# script 记录终端全部输入输出，提问照常能回答
script -q "$OUT/terminal.txt" "$PY" "$ROOT/tools/$TOOL" "$@"

echo "结束：$(net)" | tee -a "$OUT/net.txt"
echo "记录在 ${OUT#$ROOT/}/ —— 告诉 Claude「看 field 记录」"
