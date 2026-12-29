"""旧数据可见性标签回填（ADR-0033 §3）—— **引擎侧**部分。

准入层（ADR-0022）的默认口径是「**没有受众令牌 ⇒ 挡住**」（fail-closed）。
所以 ``MEMORY_ADMISSION_ENABLED=true`` 之后，升级前写入的、没带
``access_grant`` 的记忆在**引擎侧**也不可见。

数据库侧的三张表由 alembic 迁移 ``20261228_0033`` 负责（本地索引、L1 轮次、
L2 摘要）。本脚本负责**引擎侧**（向量库 / Milvus / Hindsight）。

用法::

    # 先看清楚要改哪些，不动数据
    uv run python scripts/backfill_access_grant.py --dry-run

    # 真回填
    uv run python scripts/backfill_access_grant.py

    # 只回填某个用户 / 命名空间
    uv run python scripts/backfill_access_grant.py --user-id u-alice --namespace acme

## ⚠️ 当前状态：引擎侧回填**尚未实现**，脚本会明确拒绝执行

不是「还没写完」，是**端口层面缺一个能力**：

``MemoryEngine`` 端口（``domain/engine.py``，ADR-0016）的方法里，
``update(memory_id, data, scope)`` 改的是**正文**，不是 metadata：

- mem0 适配器 → ``backend.update(memory_id, data)`` → Milvus 的 text 字段；
- Hindsight 适配器 → ``PATCH /memories/{id}`` 的 ``{"text": ...}``。

上游两个引擎的 HTTP/SDK 面都**没有「只改 metadata」**的入口
（Hindsight 的 PATCH 接受 ``text`` / ``state`` / ``reason``，不接受
metadata）。所以「给引擎侧记录补一个 metadata 键」这件事，用现有端口
**做不到**。

**为什么不能用别的方式凑**：

- 直连 Milvus 改 metadata ⇒ 绑死 mem0 形状，换引擎时静默失效
  （ADR-0016 立这条端口就是为了避免这个）。
- 删了重写 ⇒ 丢掉原记录 ID（回执与擦除对账靠 ID），且 Hindsight 的
  重写会重算 embedding 并删除派生 observation —— 副作用远超「补个标签」。

**所以本脚本现在的行为是**：统计清楚有多少条需要补、报出来，然后**明确
拒绝执行**（退出码 2），而不是假装成功。

要真正完成这件事，需要给端口加一个能力（ADR-0033 §未决）：

- 端口加 ``update_metadata(memory_id, metadata, scope)``，或
- 加一个可选能力位 ``METADATA_UPDATE``，各引擎适配器各自声明支持与否，
  不支持的引擎在**迁移脚本里**明确跳过并报出来。

在那之前，**开准入层前必须先确认引擎侧数据已带标签**（或接受存量记忆在
引擎侧不可见）。

## 回填的默认受众

``user:<memory_owner>``（private，只对属主可见）—— 理由见 ADR-0033 §3：
这是**不损失任何东西的最保守选择**（属主能看到自己写的东西，与开准入前
一致），而「谁都看不到」是数据丢失。

**已带标签的记录不动** —— 那是调用方的真实意图。回填成 private 会把
public 降级，那是权限收紧，不是迁移。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dotenv import load_dotenv  # noqa: E402


def _load_env(env_file: str | None) -> None:
    """先读凭据再清代理：内网端点在 10.x 网段，mac 的本地代理会劫持 httpx。"""

    load_dotenv(env_file)
    for key in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
    ):
        os.environ.pop(key, None)
    os.environ["NO_PROXY"] = "*"
    os.environ["no_proxy"] = "*"


_load_env(sys.argv[sys.argv.index("--env-file") + 1] if "--env-file" in sys.argv else None)

from thinkback.api.dependencies import get_memory_backend, get_memory_engine  # noqa: E402
from thinkback.domain.admission import AudienceKind, audience_token  # noqa: E402
from thinkback.domain.engine import EngineScope  # noqa: E402
from thinkback.infra.config import get_settings  # noqa: E402
from thinkback.memory.repositories import SqlAlchemyMemoryRepository  # noqa: E402

#: 引擎侧回填**未实现**时的退出码（与「无法核验」同一个语义：不是成功）。
EXIT_UNIMPLEMENTED = 2


def _owner_audience(user_id: str) -> str:
    """属主的受众令牌（与域里生成令牌的函数同一口径）。"""
    return audience_token(AudienceKind.USER, user_id)


def main() -> int:
    parser = argparse.ArgumentParser(description="引擎侧可见性标签回填")
    parser.add_argument("--dry-run", action="store_true", help="只统计不写")
    parser.add_argument("--namespace", default=None, help="只回填这个命名空间")
    parser.add_argument("--user-id", default=None, help="只回填这个用户")
    parser.add_argument("--limit", type=int, default=500, help="单批条数上限")
    parser.add_argument("--env-file", default=None, help="凭据文件路径")
    args = parser.parse_args()

    settings = get_settings()
    repository = SqlAlchemyMemoryRepository()
    backend = get_memory_backend(settings)
    engine = get_memory_engine(backend, settings)

    scanned = 0
    needs_backfill = 0
    already_tagged = 0
    not_found = 0
    failed: list[str] = []

    # 本地索引是「哪几条记忆存在」的权威来源。
    for memory in repository.list_memories_for_backfill(
        memory_scope_id=args.namespace, user_id=args.user_id, limit=args.limit
    ):
        scanned += 1
        if not memory.backend_memory_id:
            continue
        scope = EngineScope(
            user_id=memory.user_id,
            memory_scope_id=memory.memory_scope_id,
            namespace=memory.memory_scope_id,
        )
        try:
            current = engine.point_lookup(memory.backend_memory_id, scope=scope)
        except Exception as exc:  # noqa: BLE001 - 单条失败不拖垮整批
            failed.append(f"{memory.backend_memory_id}: {type(exc).__name__}")
            continue
        if current is None:
            not_found += 1
            continue
        if current.metadata.get("acl_audience"):
            already_tagged += 1
            continue
        needs_backfill += 1

    print(f"扫描 {scanned} 条｜需要回填 {needs_backfill} 条｜已有标签 {already_tagged} 条")
    print(f"｜引擎侧查无此记录 {not_found} 条｜失败 {len(failed)} 条")
    if failed:
        print(f"失败条目（前 10）：{failed[:10]}", file=sys.stderr)

    # **查不完就不能说「不用补」**：所有条目都查失败时，``needs_backfill``
    # 会是 0 —— 但那不是「都已带标签」，而是「一条都没查成」。这两种
    # 情况的结论完全相反，不能落到同一个出口码上。
    if scanned == 0:
        print("没有待查的记录 —— 本地索引里没有未打标的行。")
        return 0

    if failed and len(failed) == scanned:
        print(
            "**全部条目查询失败** —— 无法判断引擎侧是否已带标签。这不是「不用补」，是「查不了」。",
            file=sys.stderr,
        )
        return EXIT_UNIMPLEMENTED

    if needs_backfill == 0:
        print("没有需要回填的记录 —— 引擎侧数据已带受众标签。")
        return 0

    print(
        f"待回填的 {needs_backfill} 条会补上 {_owner_audience('<owner>')} 形式的属主令牌。",
        file=sys.stderr,
    )
    print(
        "引擎侧回填**尚未实现**：MemoryEngine 端口的 update() 只改正文、不改 "
        "metadata，上游两个引擎也没有「只改 metadata」的入口。\n"
        "  需要给端口加 update_metadata() 或 METADATA_UPDATE 能力位（ADR-0033 §未决）。\n"
        "  替代方案：直连向量库改 metadata —— 但那会绑死 mem0 形状，换引擎时静默失效。\n"
        "  在那之前：开准入层前请确认引擎侧存量数据已带受众标签。",
        file=sys.stderr,
    )
    if args.dry_run:
        print("（试运行：未写任何数据）")
        return EXIT_UNIMPLEMENTED
    return EXIT_UNIMPLEMENTED


if __name__ == "__main__":
    sys.exit(main())
