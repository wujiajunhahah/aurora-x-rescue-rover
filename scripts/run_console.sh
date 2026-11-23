#!/usr/bin/env bash
# 启动手机/电脑控制台。没有小车时加 --mock 用模拟器。
#   ./scripts/run_console.sh --mock
#   ./scripts/run_console.sh                  # 真实小车：电脑先连 Yahboom_ESP32_WIFI，并关掉代理软件的 TUN 模式
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
[ -x "$PY" ] || PY="$ROOT/../.venv/bin/python"   # 虚拟环境也可能建在上一级目录
[ -x "$PY" ] || PY="python3"
PYTHONPATH="$ROOT/src" exec "$PY" -m search_car.server "$@"
