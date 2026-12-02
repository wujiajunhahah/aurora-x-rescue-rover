#!/usr/bin/env bash
# 发布「项目全过程」页到 Vercel：和 3D 演示同一个站点（search-car-demo），页面在 /history/。
#   ./tools/publish_history.sh
# 视频不入 Git（AGENTS.md），发布时从 captures/recordings/mp4/ 拷进站点，只拷页面里用到的。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# 先检查页面里的脚本能不能解析：数据块里少一个引号整页时间线就不显示（2026-11-27 出过一次）
if command -v node >/dev/null; then
  node -e '
    const s = require("fs").readFileSync(process.argv[1], "utf8");
    [...s.matchAll(/<script>([\s\S]*?)<\/script>/g)].forEach((m, i) => {
      try { new Function(m[1]); } catch (e) { console.error(`第 ${i + 1} 段脚本有语法错误：${e.message}`); process.exit(1); }
    });' "$ROOT/docs/history/index.html" || { echo "页面脚本有错，没有发布" >&2; exit 1; }
  node -e '
    const s = require("fs").readFileSync(process.argv[1], "utf8");
    [...s.matchAll(/<script>([\s\S]*?)<\/script>/g)].forEach((m, i) => {
      try { new Function(m[1]); } catch (e) { console.error(`pre 页第 ${i + 1} 段脚本有语法错误：${e.message}`); process.exit(1); }
    });' "$ROOT/docs/history/pre/index.html" || { echo "pre 页脚本有错，没有发布" >&2; exit 1; }
fi
OUT="$(mktemp -d)/search-car-demo"
mkdir -p "$OUT/assets" "$OUT/history/videos"

cp -R "$ROOT/docs/viewer/." "$OUT/"            # 原有的 3D 演示，必须一起发布，否则会被覆盖掉
rm -f "$OUT/README.md"
cp "$ROOT"/docs/assets/*.jpg "$ROOT"/docs/assets/*.png "$OUT/assets/"
cp -R "$ROOT/docs/history/." "$OUT/history/"
# 避障方案 3D 回放（11-29），pre 页嵌入：three.js 和车模用站点根目录那一份
mkdir -p "$OUT/viz3d"
cp -R "$ROOT/tools/viz3d/." "$OUT/viz3d/"
rm -f "$OUT/viz3d/README.md"
sed -i '' 's#\.\./\.\./docs/viewer/#../#g' "$OUT/viz3d/index.html" "$OUT/viz3d/app.js"

missing=0
while read -r v; do
  if [ -f "$ROOT/captures/recordings/mp4/$v" ]; then
    cp "$ROOT/captures/recordings/mp4/$v" "$OUT/history/videos/"
  elif [[ "$v" == pre_* ]]; then
    echo "pre 页待补录：captures/recordings/mp4/$v（线上显示占位卡）"
  else
    echo "缺视频：captures/recordings/mp4/$v" >&2
    missing=1
  fi
done < <(grep -o 'video: "[^"]*"' "$ROOT/docs/history/index.html" "$ROOT/docs/history/pre/index.html" \
           | sed 's/^[^:]*:video: "//; s/"$//' | sort -u)
[ "$missing" = 0 ] || echo "（缺的视频在线上会显示封面但放不了）" >&2

PAGE="$OUT/history/index.html"
grep -q 'const VIDEO = "../../captures/recordings/mp4/";' "$PAGE" || { echo "页面里找不到 VIDEO 路径常量" >&2; exit 1; }
sed -i '' 's#const VIDEO = "../../captures/recordings/mp4/";#const VIDEO = "videos/";#' "$PAGE"
# 演示动画：本地是 docs/viewer/demo.html，线上发布在站点根目录
grep -q 'src="../viewer/demo.html"' "$PAGE" || { echo "页面里找不到演示动画的本地路径" >&2; exit 1; }
sed -i '' 's#src="../viewer/demo.html"#src="../demo.html"#' "$PAGE"

echo "站点内容：$OUT（$(du -sh "$OUT" | cut -f1)）"
cd "$OUT"
vercel deploy --prod --yes --name search-car-demo
echo "页面：https://search-car-demo.vercel.app/history/  ·  pre 展示页：https://search-car-demo.vercel.app/history/pre/"
