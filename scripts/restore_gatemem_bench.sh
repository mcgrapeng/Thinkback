#!/usr/bin/env bash
# 从 git pack 恢复被误删的 GateMem bench 文件（无需联网）。
#
# 背景：/tmp/gatemem 的 .git/HEAD 与 .git/config 曾被删除，只剩 objects/pack。
# 本脚本重建这两个文件，再把 revision d5363fb 的工作树 checkout 出来。
#
# 用法：bash scripts/restore_gatemem_bench.sh [checkout_dir]
#
# ⚠️ 脚本只在 checkout_dir 内操作。切勿在其它仓库目录里用
#    `git --git-dir=... checkout -- .` —— 那会按 git-dir 的索引把文件写到
#    当前工作目录，把别人的仓库覆盖掉。
set -euo pipefail

REV="d5363fba52dd9ded79a9e8439209da4bbbb2a2fa"
DIR="${1:-/tmp/gatemem}"
GIT_DIR="$DIR/.git"

if [[ ! -d "$GIT_DIR/objects/pack" ]]; then
  echo "错误：$GIT_DIR/objects/pack 不存在，无法从 pack 恢复。" >&2
  echo "备选备份：$HOME/workspace/.cache/gatemem_bench_backup/" >&2
  exit 1
fi

if [[ ! -f "$GIT_DIR/HEAD" ]]; then
  printf 'ref: refs/heads/main\n' > "$GIT_DIR/HEAD"
fi

if [[ ! -f "$GIT_DIR/config" ]]; then
  cat > "$GIT_DIR/config" <<'EOF'
[core]
	repositoryformatversion = 0
	filemode = true
	bare = false
[remote "origin"]
	url = https://github.com/rzhub/GateMem.git
	fetch = +refs/heads/*:refs/remotes/origin/*
EOF
fi

# 确认目标 commit 在对象库里
git --git-dir="$GIT_DIR" cat-file -t "$REV" >/dev/null

git --git-dir="$GIT_DIR" update-ref refs/heads/main "$REV"
git --git-dir="$GIT_DIR" symbolic-ref HEAD refs/heads/main

# 恢复所有被删文件。--work-tree 显式指定工作树，避免写到调用者的 cwd。
git --git-dir="$GIT_DIR" --work-tree="$DIR" checkout -- .

echo "已恢复 $DIR 到 $REV"
git --git-dir="$GIT_DIR" --work-tree="$DIR" status --porcelain | head
