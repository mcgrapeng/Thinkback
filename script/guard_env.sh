#!/bin/bash
# 守卫 Thinkback 仓库根的 .env：并行会话用「mv .env /tmp/xxx」模拟 CI 无 .env
# 环境时会把 .env 从仓库移走，trap 再移回来 —— 但那期间仓库是「没有 .env」的
# 状态，任何依赖 .env 的门禁（基线门禁、环境变量集中化契约）会直接红。
#
# 做法：盯住仓库根 .env；发现它消失，就从仓库外的持久备份恢复。
# 备份放在 ~/.config/thinkback/env.backup（不在 /tmp —— /tmp 会被清）。
#
# 用法：
#   scripts/guard_env.sh            # 前台守护
#   scripts/guard_env.sh --once     # 检查一次就退出

set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$REPO/.env"
BACKUP="$HOME/.config/thinkback/env.backup"

restore() {
    if [[ -f "$BACKUP" ]]; then
        cp "$BACKUP" "$ENV_FILE"
        chmod 600 "$ENV_FILE"
        echo "$(date '+%Y-%m-%d %H:%M:%S') restored .env from $BACKUP"
    else
        echo "$(date '+%Y-%m-%d %H:%M:%S') .env missing and no backup at $BACKUP" >&2
    fi
}

if [[ ! -f "$BACKUP" ]]; then
    echo "没有备份 $BACKUP；先把 .env 复制过去再启用守卫" >&2
    exit 1
fi

if [[ "${1:-}" == "--once" ]]; then
    [[ -f "$ENV_FILE" ]] || restore
    exit 0
fi

echo "guard active: $ENV_FILE (backup: $BACKUP)"
while true; do
    if [[ ! -f "$ENV_FILE" ]]; then
        restore
    fi
    sleep 5
done
