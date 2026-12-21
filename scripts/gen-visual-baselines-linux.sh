#!/usr/bin/env bash
# 在 Linux 容器里生成视觉回归基线。
#
# 为什么必须用容器：基线是**像素**。字体虽然自托管（@fontsource 打进 bundle，
# 同一个 woff2），但栅格化由系统字体引擎决定 —— macOS 的 CoreText 和 Linux
# 的 FreeType 对同一份字形、抗锯齿、字距的处理不同。所以 mac 上生成的基线
# 在 CI（linux runner）上永远对不上，反之亦然。
#
# 基线以 linux 为准（CI runner 就是 linux），所以本地要用这个脚本生成，
# 而不是 `npm run test-behaviour:visual -- --update-snapshots`。
#
# registry：容器里的网络不通 registry.npmjs.org（实测 curl 返 000，超时），
# 而 registry.npmmirror.com 能通。所以默认走镜像源，可用 NPM_REGISTRY 覆盖
# （CI 或能直连的机器上传 npmjs 更快）：
#   NPM_REGISTRY=https://registry.npmjs.org scripts/gen-visual-baselines-linux.sh
#
# 用法：scripts/gen-visual-baselines-linux.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IMAGE="mcr.microsoft.com/playwright:v1.66.0-noble"
PW_VERSION="1.66.0"
NPM_REGISTRY="${NPM_REGISTRY:-https://registry.npmmirror.com}"

echo "==> 用 $IMAGE 生成 linux 基线（npm registry: ${NPM_REGISTRY}）"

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
    npx playwright test tests/behaviour/visual-regression.spec.ts --update-snapshots
  "

echo
echo "==> 基线已生成："
ls -1 "$REPO_ROOT/web/tests/behaviour/__screenshots__/desktop" | head -20
echo "==> 在 CI（linux runner）上应直接匹配；本地 mac 上跑会因字体栅格化差异而不匹配 —— 这是预期。"
