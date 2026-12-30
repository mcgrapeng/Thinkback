#!/usr/bin/env bash
# 在 Linux 容器里验证视觉回归基线能匹配。
#
# 与 gen-visual-baselines.sh 的区别：那个生成（--update-snapshots），
# 这个**只跑不更新** —— 基线不匹配就失败。CI（linux runner）上跑的就是这个。
#
# ## 什么时候需要它
#
# 2026-12-30 起基线已跨平台收敛（中文字体自托管 + 确定性渲染旗标），
# 所以**本地在 mac 上直接跑 npm run test-behaviour:visual 就行**，不必起容器。
# 这个脚本保留下来是为了在「怀疑 CI runner 的渲染与基线生成时不一致」时，
# 能复现 CI 那个环境（playwright 官方镜像）的像素。
#
# registry：容器里的网络不通 registry.npmjs.org（实测 curl 返 000，超时），
# 而 registry.npmmirror.com 能通。默认走镜像源，可用 NPM_REGISTRY 覆盖。
#
# 用法：scripts/check-visual-baselines.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IMAGE="mcr.microsoft.com/playwright:v1.66.0-noble"
NPM_REGISTRY="${NPM_REGISTRY:-https://registry.npmmirror.com}"

echo "==> 用 $IMAGE 验证 linux 基线（只跑，不更新；npm registry: ${NPM_REGISTRY}）"

docker run --rm \
  --network host \
  -v "$REPO_ROOT:/work" \
  -w /work/web \
  -e PW_PORT=7099 \
  -e CI=1 \
  "$IMAGE" \
  bash -lc "
    set -euo pipefail
    node --version
    npm ci --registry=${NPM_REGISTRY}
    npx playwright install chromium
    npx playwright test tests/behaviour/visual-regression.spec.ts
  "

echo
echo "==> 基线匹配"
