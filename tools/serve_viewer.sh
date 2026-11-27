#!/usr/bin/env bash
# 本地打开 3D 查看器（浏览器不允许直接双击打开 ES 模块和 GLB，需要一个本地服务）
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${PORT:-8000}"
echo "最终演示动画：http://localhost:${PORT}/demo.html"
echo "零件查看器：  http://localhost:${PORT}/"
cd "$ROOT/docs/viewer"
exec python3 -m http.server "$PORT" --bind 127.0.0.1
