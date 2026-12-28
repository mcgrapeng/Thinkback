"""Hindsight 的擦除路径（端口方法的实现，拆成 mixin 便于单文件行数控制）。

Hindsight 的删除形态与 mem0 完全不同：

- **没有单条删除路由**。上游只有 ``DELETE /documents/{id}``（级联删该
  document 的 memory units 与 links）、``DELETE /memories``（清 bank 记忆）、
  ``DELETE /banks/{id}``（删整 bank）。
- **归档表删不掉**。``delete_document`` 只级联删 ``memory_units``，不动
  ``invalidated_memory_units`` —— 归档行是「原文还在、只是不可召回」的残留。
- **引擎侧历史没有 HTTP 删除入口**。``llm_requests``（LLM trace）与
  ``audit_log`` 只能等保留期清扫。

所以擦除档位封顶 ``logical``，残留位置如实登记 —— 这不是实现缺陷，是
Hindsight 的真实能力边界（ADR-0016 §2「缺可选能力走诚实降级」）。

这些方法挂在 :class:`~thinkback.memory.backends.hindsight_adapter.HindsightEngineAdapter`
上（它继承本 mixin），但单独成文件是为了让两个文件都在 500 行以内。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol
from urllib.parse import quote

from loguru import logger

from thinkback.domain.engine import EngineScope, EraseReceipt
from thinkback.domain.proof import ScanOutcome, ScanRecord
from thinkback.memory.backends.hindsight_client import (
    HINDSIGHT_ARCHIVED_STATE,
    HINDSIGHT_LIST_PAGE_LIMIT,
    HindsightApiClient,
    bank_id_for,
    list_all_states,
)


class HindsightEraseSupport(Protocol):
    """擦除路径依赖的宿主能力。

    mixin 自己不持有 ``_client``（那是适配器的），但要用到它与几个列举
    辅助方法 —— 这里把依赖写成协议，类型检查器才能验证「宿主确实提供
    了这些」，而不是等到运行时才发现缺方法。
    """

    _client: HindsightApiClient

    def _unit_of(self, bank_id: str, memory_id: str) -> dict[str, Any] | None: ...

    def _document_id_of(self, bank_id: str, memory_id: str) -> str: ...

    def point_lookup(self, memory_id: str, *, scope: EngineScope) -> Any: ...


class HindsightEraseMixin(HindsightEraseSupport):
    """Hindsight 的擦除 / 残留清理 / 残留扫描。"""

    # -- 擦除 ---------------------------------------------------------------

    def erase(self, memory_ids: Sequence[str], *, scope: EngineScope) -> EraseReceipt:
        """删除指定记录。

        实现路径：Hindsight 的 HTTP 面没有单条删除路由，所以按
        「记录 → 所属 document → 删 document」来做（上游级联删掉该
        document 的全部 memory units 与 links）。

        **被连同删除的同轮兄弟事实会如实出现在回执里** —— 引擎侧的
        删除粒度是 document，Thinkback 的擦除粒度是「这一轮的全部事实」
        （ADR-0027 要求同源兄弟一起删），两者方向一致。

        **归档行删不掉，如实说**：上游 ``delete_document`` 只级联删
        ``memory_units``，**不动** ``invalidated_memory_units``（归档表）。
        归档行是「原文还在、只是不可召回」的残留 —— HTTP 面没有删它的
        入口（只有 ``DELETE /banks/{id}`` 会连归档一起清）。所以：

        - 归档行**不出现在**回执的 ``memory_ids`` 里（它没被删）；
        - 但它的存在会由服务层的残留扫描发现并登记为残留位置。

        回执档位填 ``logical``：适配器不判定档位，由服务层按复核结果重判。
        """
        ids = [memory_id for memory_id in memory_ids if memory_id]
        if not ids:
            return EraseReceipt(
                scope="MEMORY",
                memory_ids=(),
                engine_rows_purged=0,
                residual_verified=None,
                tier_achieved="unreachable",
            )
        bank_id = bank_id_for(scope.user_id, scope.memory_scope_id or scope.namespace)
        deleted: list[str] = []
        documents: set[str] = set()
        for memory_id in ids:
            document_id = self._document_id_of(bank_id, memory_id)
            if document_id:
                documents.add(document_id)
                continue
            # 记录已不在有效表里：要么已被删，要么在归档表里。
            # 两种情况的处理**完全不同** —— 前者什么都不用做，后者要
            # 走 invalidate，而**归档行的原文还在库里**（上游没有删归档
            # 的 HTTP 入口），所以回执里**不报**它被删了：报出去就是
            # 谎报已擦除。它的残留由服务层的扫描路径发现，档位因此封顶
            # ``logical``。
            unit = self._unit_of(bank_id, memory_id)
            if unit is None:
                # 真的不存在了（已删）→ 幂等跳过。
                continue
            self._invalidate(bank_id, [memory_id])
        for document_id in sorted(documents):
            deleted.extend(self._delete_document(bank_id, document_id))
        return EraseReceipt(
            scope="MEMORY",
            memory_ids=tuple(deleted),
            engine_rows_purged=len(deleted),
            residual_verified=None,
            tier_achieved="logical",
        )

    def delete_scope(self, *, scope: EngineScope) -> tuple[str, ...]:
        """删掉某个作用域下的全部记录，返回被删的 ID。

        Hindsight 的作用域就是 bank，所以「删作用域」= 「删 bank」
        （上游 ``DELETE /banks/{id}`` 连 documents 与 bank profile 一起
        清）。返回被删的记录 ID —— 调用方要按这些 ID 清引擎侧原文。
        """
        bank_id = bank_id_for(scope.user_id, scope.memory_scope_id or scope.namespace)
        # 有效行 + 归档行都要列：``DELETE /banks/{id}`` 会连归档表一起清
        # （上游只有删整个 bank 与按 fact_type 清 bank 才清归档），所以
        # 删作用域时归档行也是被删掉的，必须报出来。
        units = list_all_states(self._client, bank_id, limit=HINDSIGHT_LIST_PAGE_LIMIT)
        deleted_ids = [str(unit.get("id", "")) for unit in units if unit.get("id")]
        try:
            self._client.delete(self._client.bank_path(bank_id, ""))
        except RuntimeError as exc:
            if "404" in str(exc):
                return ()
            raise
        return tuple(deleted_ids)

    def purge_residue(
        self,
        *,
        scope: EngineScope,
        memory_ids: Sequence[str],
        message_texts: Sequence[str],
        purge_all_messages: bool,
    ) -> EraseReceipt:
        """物理清理引擎侧残留。

        **不支持**：Hindsight 的引擎侧历史（``llm_requests`` LLM trace 与
        ``audit_log``）在 HTTP 面上没有删除入口。适配器不声明
        ``HISTORY_PURGE`` 能力位，服务层据此把擦除档位封顶为
        ``logical`` 并声明残留面 —— 这是诚实降级，不是静默失败。
        """
        _ = (scope, memory_ids, message_texts, purge_all_messages)
        return EraseReceipt(
            scope="MEMORY",
            memory_ids=tuple(memory_ids),
            engine_rows_purged=0,
            history_rows=0,
            message_rows=0,
            residual_verified=None,
            tier_achieved="unreachable",
        )

    def scan_residue(
        self,
        *,
        scope: EngineScope,
        memory_ids: Sequence[str],
        message_texts: Sequence[str],
        purge_all_messages: bool,
    ) -> ScanRecord:
        """复核引擎侧残留。

        **扫不了**：引擎侧历史表（``llm_requests`` / ``audit_log``）没有
        HTTP 读取入口，所以这里只能复核「目标记忆单元还在不在」，不能
        复核「原文有没有留在引擎侧历史里」。按三态规则，扫不了的部分
        报 ``not_scannable``，不报 ``not_found``。
        """
        _ = (message_texts, purge_all_messages)
        remaining: list[str] = []
        for memory_id in memory_ids:
            if not memory_id:
                continue
            try:
                found = self.point_lookup(memory_id, scope=scope)
            except RuntimeError as exc:
                return ScanRecord(
                    location="engine_history",
                    outcome=ScanOutcome.NOT_SCANNABLE,
                    detail=f"hindsight history scan failed: {exc}",
                )
            if found is not None:
                remaining.append(memory_id)
        if remaining:
            return ScanRecord(
                location="engine_history",
                outcome=ScanOutcome.FOUND,
                residual_count=len(remaining),
                detail=f"{len(remaining)} memory unit(s) still present in hindsight",
            )
        return ScanRecord(
            location="engine_history",
            outcome=ScanOutcome.NOT_SCANNABLE,
            detail=(
                "hindsight memory units are gone, but the engine-side history tables "
                "(llm_requests / audit_log) have no HTTP read path — not scannable"
            ),
        )

    def _delete_document(self, bank_id: str, document_id: str) -> list[str]:
        """删一个 document，返回它**实际带走**的记忆单元 ID。

        上游的响应只给条数不给 ID，所以这里先列出该 document 的单元
        再删 —— 这样回执里的 ID 集合是真实的（审计要靠它）。

        **归档行不算「带走了」**：上游 ``delete_document`` 只级联删
        ``memory_units``，不动 ``invalidated_memory_units``。所以归档行
        **不在**返回的 ID 集合里 —— 它没被删。它的残留由服务层的扫描
        登记（``scan_residue`` 看到 ``state="invalidated"`` 的行就报
        ``FOUND``），档位因此封顶在 ``logical``。

        但归档行必须被**列出来**（不是为了报成已删，而是为了知道它还在）
        —— 这条信息由 :meth:`erase` 的调用方通过残留扫描获得。
        """
        units = list_all_states(
            self._client, bank_id, document_id=document_id, limit=HINDSIGHT_LIST_PAGE_LIMIT
        )
        unit_ids = [
            str(unit.get("id", ""))
            for unit in units
            if unit.get("id") and unit.get("state") != HINDSIGHT_ARCHIVED_STATE
        ]
        try:
            self._client.delete(
                self._client.bank_path(bank_id, f"/documents/{quote(document_id, safe='')}")
            )
        except RuntimeError as exc:
            if "404" in str(exc):
                logger.bind(document_id=document_id).warning(
                    "hindsight document already gone; treating as deleted"
                )
                return unit_ids
            raise
        return unit_ids

    def _invalidate(self, bank_id: str, memory_ids: Sequence[str]) -> None:
        """把记忆单元标记为失效（归档但不可召回）。

        这是 Hindsight 面上**唯一**的单条删除等价操作：记录仍在库里
        （原文还在），但不再被召回。适配器不把它当作「已物理擦除」。

        **用逐条 ``PATCH`` 而不是批量 ``POST /memories/invalidate``**：
        批量端点是 **v1.4.x 才有的**（v1.3.2 没有），而逐条
        ``PATCH /memories/{id}`` 带 ``state="invalidated"`` 在 **v1.3.2 与
        v1.4.1 上都有**（上游 ``api/http.py`` 的 ``update_memory``，语义与
        批量端点逐条调用完全一致）。用逐条 PATCH 就不必把「Hindsight
        版本」变成适配器的前置条件 —— 少一条只在特定版本上才成立的依赖。

        **失败必须抛出去**：吞掉异常等于把「没删掉」记成「删掉了」。
        抛出去让擦除失败重试，比谎报完成好。
        """
        for memory_id in memory_ids:
            if not memory_id:
                continue
            self._client.patch(
                self._client.bank_path(bank_id, f"/memories/{quote(memory_id, safe='')}"),
                json_body={"state": HINDSIGHT_ARCHIVED_STATE, "reason": "thinkback erase"},
            )
