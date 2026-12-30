#!/usr/bin/env bash
# 生成视觉回归基线。
#
# ## 现在可以在 mac 上生成了（2026-12-30 起）
#
# 此前**必须**在 Linux 容器里生成：基线是像素，而像素取决于字体的栅格化 ——
# macOS 的 CoreText 和 Linux 的 FreeType 对同一份字形、抗锯齿、字距的处理不同。
# 叠加 Linux 默认开 LCD 子像素渲染（中文会带红蓝彩边），同一段中文在两端的
# 像素根本不是一回事，基线只在「生成它的那个系统」上匹配。
#
# 现在两处都改了：
#   1. 中文字体自托管（@fontsource/noto-sans-sc 简体中文子集，OFL-1.1）——
#      不再走系统字体，两端用同一份 woff2 里的同一套字形。
#   2. playwright.config.ts 加了确定性渲染的 Chromium 旗标
#      （--disable-lcd-text 等）—— 把两端的抗锯齿路径拉到同一条。
#
# 实测（mac vs GitHub ubuntu-latest，同一份代码）：
#   系统字体 + 无旗标 → 1.94%（逼近 2% 阈值）
#   自托管 + 无旗标 → 0.68%
#   自托管 + 全套旗标 → **0.04%**
#
# 所以基线不再绑定平台，`scripts/gen-visual-baselines-linux.sh` 只在需要
# 复现「CI runner 上生成的像素」时才用。日常在 mac 上生成即可：
#
#   npm run test-behaviour:visual -- --update-snapshots
#
# 生成后请跑一次验证（确认基线自洽、没有飘）：
#   npm run test-behaviour:visual
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT/web"

PORT="${PW_PORT:-7099}"

echo "==> 在本机生成视觉基线（端口 ${PORT}）"
echo "==> 提示：基线已跨平台收敛（自托管中文字体 + 确定性渲染旗标），"
echo "==>       但仍建议在生成后跑一次 npm run test-behaviour:visual 确认自洽。"

VITE_USE_MOCK=1 FRONTEND_PORT="$PORT" npx playwright test \
  tests/behaviour/visual-regression.spec.ts --update-snapshots

echo
echo "==> 基线已生成："
ls -1 "$REPO_ROOT/web/tests/behaviour/__screenshots__/desktop" | head -20
echo "==> 提交前请跑一次 npm run test-behaviour:visual 验证。"
