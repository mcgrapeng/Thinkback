#!/usr/bin/env bash
# 在 Linux 容器里验证视觉回归基线能匹配。
#
# 与 gen-visual-baselines-linux.sh 的区别：那个生成（--update-snapshots），
# 这个**只跑不更新** —— 基线不匹配就失败。CI（linux runner）上跑的就是这个。
#
# registry：容器里的网络不通 registry.npmjs.org（实测 curl 返 000，超时），
# 而 registry.npmmirror.com 能通。默认走镜像源，可用 NPM_REGISTRY 覆盖。
#
# 用法：scripts/check-visual-baselines-linux.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IMAGE="mcr.microsoft.com/playwright:v1.66.0-noble"
PW_VERSION="1.66.0"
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
