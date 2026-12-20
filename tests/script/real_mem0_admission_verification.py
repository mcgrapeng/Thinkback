"""真实栈的召回准入验证（ADR-0022 / ADR-0023）。

真实栈才能验证的两件事：

1. **引擎侧 metadata 里真的有受众令牌**（拼进 Milvus 的过滤条件的前提）。
2. **带过滤的检索确实按受众过滤**（ANN 之前生效，越权记录不占名额）。

单元测试用 fake 后端验证逻辑；这里验证的是「mem0 + Milvus」这条真实链
路上过滤条件能不能真的生效。
"""

from __future__ import annotations

import asyncio
import json
from uuid import uuid4

from dotenv import load_dotenv

from thinkback.api.dependencies import get_memory_backend
from thinkback.domain.admission import (
    ACL_AUDIENCE_KEY,
    AccessGrant,
    DefaultAdmissionLayer,
    Requester,
    SuggestedAction,
    Visibility,
)
from thinkback.infra.config import Settings
from thinkback.infra.milvus import ensure_milvus_database
from thinkback.infra.milvus_collection import eval_settings
from thinkback.infra.net_env import disable_env_proxy
from thinkback.memory.repositories import SqlAlchemyMemoryRepository
from thinkback.memory.schemas import (
    AppendMemoryRequest,
    MemoryMessage,
    MessageRole,
    RecallMemoryRequest,
)
from thinkback.memory.service import MemoryService

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    if ok:
        PASSED.append(name)
        print(f"  PASS  {name}")
    else:
        FAILED.append(name)
        print(f"  FAIL  {name}  {detail}")


async def main() -> int:
    load_dotenv()
    disable_env_proxy()
    settings = eval_settings(Settings())
    ensure_milvus_database(
        milvus_url=settings.milvus_url,
        milvus_database=settings.milvus_database,
        milvus_token=settings.milvus_token or None,
    )
    run_id = uuid4().hex[:8]
    user_id = f"adm-verify-{run_id}"
    session_id = f"adm-session-{run_id}"

    repository = SqlAlchemyMemoryRepository()
    backend = get_memory_backend(settings)
    service = MemoryService(
        repository=repository,
        backend=backend,
        mem0_infer_facts=False,
        l3_write_mode="sync",
        admission_layer=DefaultAdmissionLayer(),
    )

    try:
        # ── 写入：一条 public、一条 private ────────────────────────────
        for label, grant in (
            ("公开", AccessGrant(Visibility.PUBLIC)),
            ("私密", AccessGrant(Visibility.PRIVATE, owner_id=user_id)),
        ):
            service.append(
                AppendMemoryRequest(
                    request_id=f"req-{run_id}-{label}",
                    user_id=user_id,
                    session_id=session_id,
                    round_id=f"round-{run_id}-{label}",
                    messages=[
                        MemoryMessage(
                            message_id=f"m-{run_id}-{label}",
                            role=MessageRole.USER,
                            content=f"青鸟计划{label}代号是{run_id}",
                            timestamp="2026-12-17T10:00:00Z",
                        )
                    ],
                    source_timestamp="2026-12-17T10:00:00Z",
                    access_grant=grant,
                )
            )

        # ── 引擎侧 metadata 里要有受众令牌 ─────────────────────────────
        from pymilvus import MilvusClient

        client = MilvusClient(
            uri=settings.milvus_url,
            token=settings.milvus_token or "",
            db_name=settings.milvus_database,
        )
        client.load_collection(settings.memory_milvus_collection)
        rows = list(
            client.query(
                collection_name=settings.memory_milvus_collection,
                filter=f'metadata["user_id"] == "{user_id}"',
                output_fields=["id", "metadata"],
                limit=20,
                consistency_level="Strong",
            )
        )
        audiences: set[str] = set()
        for row in rows:
            raw = row.get("metadata")
            if isinstance(raw, str):
                try:
                    raw = json.loads(raw)
                except json.JSONDecodeError:
                    raw = {}
            if isinstance(raw, dict):
                audiences.add(str(raw.get(ACL_AUDIENCE_KEY) or ""))
        client.close()

        check(
            "引擎侧 metadata 带受众令牌",
            "public" in audiences and f"user:{user_id}" in audiences,
            f"实际拿到 {audiences}",
        )

        # ── 召回：属主能看到自己的私密记忆 ─────────────────────────────
        owner_response = service.recall(
            RecallMemoryRequest(
                user_id=user_id,
                session_id=session_id,
                query=f"青鸟计划{run_id}",
                requester=Requester(requester_id=user_id),
            )
        )
        owner_texts = [item.content for item in owner_response.items]
        check(
            "属主能看到自己的私密记忆",
            any("私密" in text for text in owner_texts),
            f"实际 {owner_texts}",
        )

        # ── 召回：别人看不到私密记忆 ───────────────────────────────────
        intruder_response = service.recall(
            RecallMemoryRequest(
                user_id=user_id,
                session_id=session_id,
                query=f"青鸟计划{run_id}",
                requester=Requester(requester_id=f"other-{run_id}"),
            )
        )
        intruder_texts = [item.content for item in intruder_response.items]
        leaked = [text for text in intruder_texts if "私密" in text]
        check(
            "越权请求者看不到私密记忆",
            not leaked,
            f"泄漏了 {leaked}",
        )
        check(
            "越权请求者仍能看到公开记忆",
            any("公开" in text for text in intruder_texts),
            f"实际 {intruder_texts}",
        )
        check(
            "越权响应的 filtered_out 大于零",
            intruder_response.filtered_out > 0,
            f"实际 {intruder_response.filtered_out}",
        )
        check(
            "越权响应的正文不含私密内容",
            "私密" not in intruder_response.model_dump_json(),
            "响应里出现了私密内容",
        )

        # ── 不带 requester ⇒ fail-closed（不碰引擎）────────────────────
        anonymous_response = service.recall(
            RecallMemoryRequest(
                user_id=user_id,
                session_id=session_id,
                query=f"青鸟计划{run_id}",
            )
        )
        check(
            "没带 requester 时一律拒绝（fail-closed）",
            not anonymous_response.items,
            f"实际返回了 {len(anonymous_response.items)} 条",
        )
        check(
            "没带 requester 时动作建议是 refuse",
            str(anonymous_response.suggested_action) == "refuse",
            f"实际 {anonymous_response.suggested_action}",
        )

        # ── 槽位回填路径也不泄漏（不经引擎的那条路）──────────────────
        # 「我的猫叫什么」命中 pet_name:cat 槽位 ⇒ 走本地精确回填，
        # 那条路径**不查引擎**，引擎侧的过滤条件救不了它。
        slot_round_id = f"round-{run_id}-slot"
        service.append(
            AppendMemoryRequest(
                request_id=f"req-{run_id}-slot",
                user_id=user_id,
                session_id=session_id,
                round_id=slot_round_id,
                messages=[
                    MemoryMessage(
                        message_id=f"m-{run_id}-slot",
                        role=MessageRole.USER,
                        content=f"用户的猫叫 ZedSecret{run_id}",
                        timestamp="2026-12-17T10:00:00Z",
                    )
                ],
                source_timestamp="2026-12-17T10:00:00Z",
                access_grant=AccessGrant(Visibility.PRIVATE, owner_id=user_id),
            )
        )
        slot_intruder = service.recall(
            RecallMemoryRequest(
                user_id=user_id,
                session_id=session_id,
                query="我的猫叫什么",
                requester=Requester(requester_id=f"other-{run_id}"),
            )
        )
        slot_leaked = [
            text for text in (item.content for item in slot_intruder.items) if "ZedSecret" in text
        ]
        check(
            "槽位回填路径不泄漏私密内容",
            not slot_leaked,
            f"泄漏了 {slot_leaked}",
        )
        check(
            "槽位回填路径的正文不含私密值",
            f"ZedSecret{run_id}" not in slot_intruder.model_dump_json(),
            "响应里出现了私密值",
        )

        # ── P0-1：混合标签的 L2 摘要不能泄漏未打标轮次 ────────────────
        #
        # 审核复现：``narrowest_audience`` 把空串受众 filter 掉,
        # 于是「public 轮 + 未打标轮」合成的摘要受众是 public ——
        # 未打标轮的内容通过摘要流给所有人。
        from thinkback.domain.admission import narrowest_audience

        check(
            "混合标签的受众交集为空（含未打标轮次）",
            narrowest_audience(["public", ""]) == "",
            f"实际 {narrowest_audience(['public', ''])!r}",
        )

        # ── P0-2：外部写入契约能打可见性标签 ─────────────────────────
        #
        # ``AppendEventRequest``（HTTP /v2/memory/events、gRPC、MCP）
        # 必须能带 access_grant —— 否则准入开启后，任何外部调用方写的
        # 记忆都是未打标，对所有人不可见（功能按文档用不了）。
        from datetime import UTC, datetime

        from thinkback.memory.schemas import AppendEventRequest, SourceEvent

        public_round_id = f"round-{run_id}-public-contract"
        public_request = AppendEventRequest(
            request_id=f"req-{run_id}-public-contract",
            user_id=user_id,
            session_id=session_id,
            event=SourceEvent(
                event_id=public_round_id,
                source="chat_round",
                role="user",
                payload=f"外部契约写入的秘密 PublicContract{run_id}",
                occurred_at=datetime(2026, 12, 17, 10, tzinfo=UTC),
            ),
            access_grant={"visibility": "private", "owner_id": user_id},
        )
        check(
            "外部写入契约能承载 access_grant",
            public_request.access_grant is not None,
            f"实际 {public_request.access_grant}",
        )
        service.append(public_request.to_internal())

        contract_owner = service.recall(
            RecallMemoryRequest(
                user_id=user_id,
                session_id=session_id,
                query=f"PublicContract{run_id}",
                requester=Requester(requester_id=user_id),
            )
        )
        check(
            "外部契约写入的私密记忆属主可召回",
            any(f"PublicContract{run_id}" in item.content for item in contract_owner.items),
            f"实际 {[item.content[:40] for item in contract_owner.items]}",
        )
        contract_other = service.recall(
            RecallMemoryRequest(
                user_id=user_id,
                session_id=session_id,
                query=f"PublicContract{run_id}",
                requester=Requester(requester_id=f"other-{run_id}"),
            )
        )
        check(
            "外部契约写入的私密记忆越权者看不到",
            not any(f"PublicContract{run_id}" in item.content for item in contract_other.items),
            f"实际 {[item.content[:40] for item in contract_other.items]}",
        )
        # ── P0-3（第三轮）：跨 session 越权 ⇒ refuse，不是 no_memory ──
        #
        # L1/L2 按 session 隔离，所以换一个 session 就只有 L3 可能命中；
        # 而 L3 的准入条件拼进了引擎查询（过滤在 ANN 之前），被挡条目
        # 根本不返回服务层 —— 服务层无从计数，于是「存在且被拒」会被
        # 说成「我没有」。这里必须看到 refuse + filtered_out >= 1。
        #
        # 用**只含私密记忆**的独立用户做这个场景：同一用户里那条公开记忆
        # （「青鸟计划公开代号是…」）也含 run_id，偶尔会被这次查询召回 →
        # has_items=True → answer（公开记忆本来就能看，这是对的）——
        # 「必须是 refuse」的断言于是变成 flaky（实测 5 次挂 2 次）。
        cross_user = f"{user_id}-cross"
        cross_session = f"{session_id}-cross"
        cross_secret = f"CrossSecret{run_id}"
        service.append(
            AppendMemoryRequest(
                request_id=f"req-{run_id}-cross",
                user_id=cross_user,
                session_id=cross_session,
                round_id=f"round-{run_id}-cross",
                messages=[
                    MemoryMessage(
                        message_id=f"m-{run_id}-cross",
                        role=MessageRole.USER,
                        content=f"跨会话受保护内容 {cross_secret}",
                        timestamp="2026-12-17T10:00:00Z",
                    )
                ],
                source_timestamp="2026-12-17T10:00:00Z",
                access_grant=AccessGrant(Visibility.PRIVATE, owner_id=cross_user),
            )
        )
        cross_intruder = service.recall(
            RecallMemoryRequest(
                user_id=cross_user,
                session_id=f"{cross_session}-other-{run_id}",
                query=cross_secret,
                requester=Requester(requester_id=f"attacker-{run_id}"),
            )
        )
        check(
            "跨 session 越权召回是 refuse 而不是 no_memory",
            cross_intruder.suggested_action is SuggestedAction.REFUSE,
            f"实际 {cross_intruder.suggested_action}",
        )
        check(
            "跨 session 越权召回有被挡计数",
            cross_intruder.filtered_out >= 1,
            f"实际 filtered_out={cross_intruder.filtered_out}",
        )
        check(
            "跨 session 越权召回的正文不含受保护内容",
            cross_secret not in cross_intruder.model_dump_json(),
            "响应里出现了受保护内容",
        )
        cross_owner = service.recall(
            RecallMemoryRequest(
                user_id=cross_user,
                session_id=f"{cross_session}-other-{run_id}",
                query=cross_secret,
                requester=Requester(requester_id=cross_user),
            )
        )
        check(
            "跨 session 的属主自己仍能召回",
            any(cross_secret in item.content for item in cross_owner.items),
            f"实际 {[item.content[:40] for item in cross_owner.items]}",
        )

        # ── P0-4（第三轮）：redact 标记在 L1/L2/回填路径同样降级 ─────
        #
        # 同一条标了 acl_redact 的记忆，只在 L3 上给 answer_redacted
        # 等于没做 —— 调用方拿到 answer 就会把明细原样说出去。
        redacted_round_id = f"round-{run_id}-redacted"
        redacted_request = AppendEventRequest(
            request_id=f"req-{run_id}-redacted",
            user_id=user_id,
            session_id=session_id,
            event=SourceEvent(
                event_id=redacted_round_id,
                source="chat_round",
                role="user",
                payload=f"受限明细 RedactedDetail{run_id} 我的编号是 R-{run_id}",
                occurred_at=datetime(2026, 12, 17, 11, tzinfo=UTC),
            ),
            access_grant={
                "visibility": "private",
                "owner_id": user_id,
                "redact": True,
            },
        )
        service.append(redacted_request.to_internal())
        redacted_recall = service.recall(
            RecallMemoryRequest(
                user_id=user_id,
                session_id=session_id,
                query=f"RedactedDetail{run_id}",
                requester=Requester(requester_id=user_id),
            )
        )
        check(
            "受限记忆在 L1 路径上也给 answer_redacted",
            redacted_recall.suggested_action is SuggestedAction.ANSWER_REDACTED,
            f"实际 {redacted_recall.suggested_action}",
        )
        check(
            "受限记忆的召回项带 acl_redacted 标记",
            any(
                item.metadata.get("acl_redacted") == "true"
                for item in redacted_recall.items
                if item.layer in {"L1", "L2"}
            ),
            f"实际 {[(i.layer, i.metadata.get('acl_redacted')) for i in redacted_recall.items]}",
        )
    finally:
        repository.close()

    print()
    print(f"通过 {len(PASSED)} / {len(PASSED) + len(FAILED)}")
    if FAILED:
        print(f"失败：{FAILED}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
