#!/usr/bin/env bash
# 在 Linux 容器里验证视觉回归基线能匹配。
#
# 与 gen-visual-baselines-linux.sh 的区别：那个生成（--update-snapshots），
# 这个**只跑不更新** —— 基线不匹配就失败。CI（linux runner）上跑的就是这个。
#
# 用法：scripts/check-visual-baselines-linux.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IMAGE="mcr.microsoft.com/playwright:v1.66.0-noble"
PW_VERSION="1.66.0"

echo "==> 用 $IMAGE 验证 linux 基线（只跑，不更新）"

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
    npm ci
    npx playwright install chromium
    npx playwright test tests/behaviour/visual-regression.spec.ts
  "

echo
echo "==> 基线匹配"
