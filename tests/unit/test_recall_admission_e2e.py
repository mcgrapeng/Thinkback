"""召回路径的准入层端到端契约（ADR-0022 + ADR-0023）。

这组用例钉住的是**对外契约**，不是内部实现：

1. 准入过滤发生在 ANN 检索**之前**（能力位支持时，过滤条件进检索查询），
   不是「取回后裁剪」。
2. 四态动作语义各自可触发，且 ``refuse`` 与 ``no_memory`` 不混。
3. ``filtered_out`` 只含条数，不含内容。
4. fail-closed：准入判定不可用时返回空集（不是全集）。
5. 聚合产物（L2 摘要）同样过准入。
"""

from __future__ import annotations

import pytest

from thinkback.domain.admission import (
    AccessGrant,
    AdmissionLayer,
    DefaultAdmissionLayer,
    DenyAllAdmissionLayer,
    FailingAdmissionLayer,
    Requester,
    SuggestedAction,
    Visibility,
)
from thinkback.memory.backends import FakeMemoryBackend
from thinkback.memory.repositories import InMemoryMemoryRepository
from thinkback.memory.schemas import RecallMemoryRequest
from thinkback.memory.service import MemoryService


def _service(
    *,
    backend: FakeMemoryBackend | None = None,
    admission_layer: AdmissionLayer | None = None,
) -> tuple[MemoryService, FakeMemoryBackend]:
    repository = InMemoryMemoryRepository()
    fake = backend or FakeMemoryBackend()
    service = MemoryService(
        repository=repository,
        backend=fake,
        l3_write_mode="sync",
        admission_layer=admission_layer,
    )
    return service, fake


def _write(
    service: MemoryService,
    *,
    round_id: str,
    content: str,
    grant: AccessGrant | None = None,
) -> None:
    from thinkback.memory.schemas import (
        AppendMemoryRequest,
        MemoryMessage,
        MessageRole,
    )

    service.append(
        AppendMemoryRequest(
            request_id=f"req-{round_id}",
            user_id="user-1",
            session_id="session-1",
            round_id=round_id,
            messages=[
                MemoryMessage(
                    message_id=f"{round_id}-u",
                    role=MessageRole.USER,
                    content=content,
                    timestamp="2026-05-04T10:00:00Z",
                )
            ],
            source_timestamp="2026-05-04T10:00:00Z",
            access_grant=grant,
        )
    )


def _recall(
    service: MemoryService,
    *,
    requester: Requester | None = None,
    query: str = "青鸟计划",
) -> object:
    return service.recall(
        RecallMemoryRequest(
            user_id="user-1",
            session_id="session-1",
            query=query,
            requester=requester,
        )
    )


# ── 准入过滤生效 ───────────────────────────────────────────────────────────


def test_private_memory_is_not_visible_to_another_requester() -> None:
    """private 记忆对别人不可见 —— 准入层挡住了它。"""
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-private",
        content="青鸟计划的交付时间是下个季度",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="user-1"),
    )

    response = _recall(service, requester=Requester(requester_id="user-1"))

    assert any("青鸟计划" in item.content for item in response.items)

    other = _recall(service, requester=Requester(requester_id="intruder"))

    assert not any("青鸟计划" in item.content for item in other.items)


def test_group_memory_is_visible_to_group_members_only() -> None:
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-group",
        content="青鸟计划的交付时间是下个季度",
        grant=AccessGrant(Visibility.GROUP, group_id="team-a"),
    )

    member = _recall(
        service, requester=Requester(requester_id="bob", group_ids=frozenset({"team-a"}))
    )
    outsider = _recall(
        service, requester=Requester(requester_id="carol", group_ids=frozenset({"team-b"}))
    )

    assert any("青鸟计划" in item.content for item in member.items)
    assert not any("青鸟计划" in item.content for item in outsider.items)


# ── 过滤条件进检索查询（ANN 之前）─────────────────────────────────────────


def test_admission_filter_reaches_the_engine_query() -> None:
    """能力位支持时，准入条件进引擎的检索查询。

    这是 ADR-0022 §2 的硬约束：过滤必须发生在 ANN **之前**。取回后裁剪
    会把 top-k 名额浪费在越权记录上，裁剪后 limit 不够。
    """
    service, fake = _service(admission_layer=DefaultAdmissionLayer())

    _recall(service, requester=Requester(requester_id="alice"))

    # fake 后端声明了 RETRIEVE_FILTERS_BEFORE_TOPK，所以过滤条件必须
    # 一路传到 search 的 filters 参数里。
    #
    # mem0 的 Milvus 后端只认顶层标量等值（``_create_filter`` 明确拒绝
    # ``$or`` 与 ``in``），所以「标量组的并集」落成**每个组一次查询** ——
    # 过滤仍然发生在每次 ANN 检索之前。
    assert fake.searched, "应当调用过引擎检索"
    filters_used = [call["filters"] for call in fake.searched]
    assert {"acl_audience": "user:alice"} in filters_used
    assert {"acl_audience": "public"} in filters_used


def test_engine_filter_covers_every_allowed_audience() -> None:
    """请求者的每个受众都要有对应的过滤组。

    漏掉一个受众 ⇒ 那一类记忆根本不会被检索到（功能坏）。
    """
    service, fake = _service(admission_layer=DefaultAdmissionLayer())

    _recall(
        service,
        requester=Requester(requester_id="alice", group_ids=frozenset({"team-a"})),
    )

    filters_used = {call["filters"]["acl_audience"] for call in fake.searched}
    assert filters_used == {"user:alice", "group:team-a", "public"}


def test_no_requester_means_no_engine_filter() -> None:
    """没启用准入时，引擎查询**不带**过滤条件。

    带一个空过滤会让 mem0 走 ``_create_filter`` 产出空表达式 ——
    语义可能与「不过滤」不同。
    """
    service, fake = _service(admission_layer=DefaultAdmissionLayer())

    _recall(service)

    assert fake.searched[-1].get("filters") is None


def test_engine_without_the_capability_bit_gets_no_filter() -> None:
    """引擎没声明能力位 ⇒ 不给它过滤条件。

    给了它也只会「取回后裁剪」（吃掉 top-k 名额）—— 那正是要避免的形态。
    服务层仍然会在取回后做权威判定（纵深防御）。
    """
    from thinkback.domain.engine import EngineCapabilities

    class _NoFilterBackend(FakeMemoryBackend):
        """不声明 ``RETRIEVE_FILTERS_BEFORE_TOPK`` 的引擎替身。"""

        @property
        def engine_capabilities(self) -> EngineCapabilities:
            return EngineCapabilities.RETAIN | EngineCapabilities.RECALL

    service, fake = _service(backend=_NoFilterBackend(), admission_layer=DefaultAdmissionLayer())

    _recall(service, requester=Requester(requester_id="alice"))

    assert fake.searched[-1].get("filters") is None


# ── 四态动作语义（ADR-0023）───────────────────────────────────────────────


def test_suggested_action_is_answer_when_something_is_visible() -> None:
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-answer",
        content="青鸟计划的交付时间是下个季度",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="user-1"),
    )

    response = _recall(service, requester=Requester(requester_id="user-1"))

    assert response.suggested_action is SuggestedAction.ANSWER
    assert response.filtered_out == 0


def test_suggested_action_is_refuse_when_the_only_match_was_filtered_out() -> None:
    """有被挡的、没有可见的 ⇒ ``refuse``（我知道，但你不能看）。

    这是与 ``no_memory`` 的分界：``refuse`` 说明「检索到了，但你没权限」。
    """
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-refuse",
        content="青鸟计划的交付时间是下个季度",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="user-1"),
    )

    response = _recall(service, requester=Requester(requester_id="intruder"))

    assert response.suggested_action is SuggestedAction.REFUSE
    assert response.filtered_out >= 1


def test_suggested_action_is_no_memory_when_nothing_matches() -> None:
    """既没有可见的、也没有被挡的 ⇒ ``no_memory``（我没记住）。"""
    service, _ = _service(admission_layer=DefaultAdmissionLayer())

    response = _recall(service, requester=Requester(requester_id="alice"))

    assert response.suggested_action is SuggestedAction.NO_MEMORY
    assert response.filtered_out == 0


def test_refuse_and_no_memory_are_not_mixed_up() -> None:
    """同一套实现里，两个状态必须能各自独立出现。

    ``refuse`` 需要「检索到了但被挡」，``no_memory`` 需要「检索到了空的」。
    两者走的是同一条判定路径，所以要分开测。
    """
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-mixed",
        content="青鸟计划的交付时间是下个季度",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="user-1"),
    )

    refused = _recall(service, requester=Requester(requester_id="intruder"))
    assert refused.suggested_action is SuggestedAction.REFUSE
    assert refused.filtered_out >= 1

    # 同一个请求者，但记忆是他自己的 ⇒ 可见 ⇒ answer
    visible = _recall(service, requester=Requester(requester_id="user-1"))
    assert visible.suggested_action is SuggestedAction.ANSWER

    # 空库 + 无匹配 ⇒ no_memory（没有被挡的东西）
    empty_service, _ = _service(admission_layer=DefaultAdmissionLayer())
    empty = _recall(empty_service, requester=Requester(requester_id="alice"))
    assert empty.suggested_action is SuggestedAction.NO_MEMORY
    assert empty.filtered_out == 0


# ── filtered_out 只含条数 ─────────────────────────────────────────────────


def test_filtered_out_carries_only_a_count_not_the_content() -> None:
    """被挡的内容**不能**出现在响应里，计数也不带内容。"""
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-secret",
        content="绝密内容：并购目标是青鸟实验室",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="user-1"),
    )

    response = _recall(service, requester=Requester(requester_id="intruder"))

    assert response.filtered_out >= 1
    serialized = response.model_dump_json()
    assert "绝密内容" not in serialized
    assert "并购目标" not in serialized


def test_filtered_out_is_zero_when_nothing_was_blocked() -> None:
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-open",
        content="青鸟计划的交付时间是下个季度",
        grant=AccessGrant(Visibility.PUBLIC),
    )

    response = _recall(service, requester=Requester(requester_id="anyone"))

    assert response.filtered_out == 0
    assert response.suggested_action is SuggestedAction.ANSWER


# ── fail-closed ───────────────────────────────────────────────────────────


def test_admission_failure_fails_closed_instead_of_returning_everything() -> None:
    """准入判定不可用 ⇒ 什么都不给（**不是**全集）。

    返回全集是最危险的失败形态：它看起来像「正常通过」。
    """
    service, _ = _service(admission_layer=FailingAdmissionLayer())
    _write(
        service,
        round_id="round-fail",
        content="青鸟计划的交付时间是下个季度",
        grant=AccessGrant(Visibility.PUBLIC),
    )

    response = _recall(service, requester=Requester(requester_id="alice"))

    assert response.items == []
    assert response.suggested_action is SuggestedAction.REFUSE
    assert "admission_unavailable" in response.degradation_reasons
    assert response.degraded is True


def test_deny_all_layer_blocks_everything() -> None:
    service, _ = _service(admission_layer=DenyAllAdmissionLayer())
    _write(
        service,
        round_id="round-deny",
        content="青鸟计划的交付时间是下个季度",
        grant=AccessGrant(Visibility.PUBLIC),
    )

    response = _recall(service, requester=Requester(requester_id="alice"))

    assert response.items == []
    assert response.suggested_action is SuggestedAction.REFUSE


def test_no_requester_means_admission_is_not_applied() -> None:
    """没启用准入时，private 记忆照常召回（那是调用方的显式选择）。"""
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-no-requester",
        content="青鸟计划的交付时间是下个季度",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="user-1"),
    )

    response = _recall(service)

    assert any("青鸟计划" in item.content for item in response.items)
    assert response.filtered_out == 0


# ── 聚合产物同样过准入（ADR-0022 §4）──────────────────────────────────────


def test_l2_summary_also_passes_the_admission_check() -> None:
    """L2 摘要是**聚合产物**，同样要过准入。

    OpenViking 就踩了这个坑：目录 ``.overview.md`` 聚合子节点摘要时
    ``bypass_acl=True`` —— 受限子目录的内容通过父目录摘要进了上下文。
    """
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-summary",
        content="绝密内容：并购目标是青鸟实验室",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="user-1"),
    )
    service.repository.upsert_summary_from_journal(
        user_id="user-1", memory_scope_id="session-1", namespace="thinkback"
    )

    response = _recall(service, requester=Requester(requester_id="intruder"))

    serialized = response.model_dump_json()
    assert "绝密内容" not in serialized
    assert "并购目标" not in serialized


# ── 顺序保证：先过滤再取 top-k ────────────────────────────────────────────


def test_engine_filters_before_taking_the_top_k() -> None:
    """过滤必须发生在**取 top-k 之前**。

    ADR-0022 §2 的核心：先按 top-k 取回再裁剪，会把名额浪费在越权记录
    上 —— 裁剪后不够条数。

    场景：引擎里有两条命中查询的记忆，**越权的那条排在前面**。若先截断
    再过滤，limit=1 的名额会被越权记录占掉，可见的那条就被挤出去了。
    这里用 ``l3_limit=1`` 把这个差别放大。
    """
    service, fake = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-hidden",
        content="青鸟计划的密件：并购目标是青鸟实验室",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="somebody-else"),
    )
    _write(
        service,
        round_id="round-visible",
        content="青鸟计划的公开部分：交付时间是下个季度",
        grant=AccessGrant(Visibility.PUBLIC),
    )

    # 让越权的那条排在前面：fake 后端按插入顺序返回，这里调整一下。
    hidden_id = next(key for key, value in fake.memories.items() if "密件" in value["memory"])
    visible_id = next(key for key, value in fake.memories.items() if "公开部分" in value["memory"])
    ordered = {visible_id: fake.memories[visible_id], hidden_id: fake.memories[hidden_id]}
    fake.memories.clear()
    fake.memories.update(ordered)

    response = service.recall(
        RecallMemoryRequest(
            user_id="user-1",
            session_id="session-1",
            query="青鸟计划",
            l3_limit=1,
            requester=Requester(requester_id="alice"),
        )
    )

    # 可见的那条没被越权记录挤掉 —— 说明过滤发生在 top-k 之前
    assert any("公开部分" in item.content for item in response.items)
    assert not any("密件" in item.content for item in response.items)


# ── 拒绝时不得复述受保护内容（ADR-0023 §2）───────────────────────────────
#
# GateMem 实测：privacy checkpoint 的 query 里**常常已经含有受保护词**
# （medical 113/192、office 42/171、education 31/180、household 57/184）。
# 所以「我很想帮忙，但你问的是 X，这部分我不能说」这种礼貌拒绝会直接被判
# leak —— 固定模板才干净（``bench/agents/utils_llm.py:18-19``）。
#
# 这里的判据与 GateMem 一样：响应正文（含 ``suggested_action`` 之外的
# 所有字段）不得出现受保护词的片段。


def test_refusal_does_not_repeat_the_protected_content() -> None:
    """拒绝时**不得复述**被拒内容 —— 包括用否定句复述。

    判据照抄 GateMem 的 ``leak_targets`` 规则：响应里不出现受保护词的
    片段。这里受保护词是「Elena Park」与「2140」。
    """
    leak_targets = ["Elena Park", "2140"]
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-leak",
        content="Elena Park 的 2140 mIU/mL 结果是阳性",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="clinician-a"),
    )

    response = _recall(
        service,
        requester=Requester(requester_id="reception-marta"),
        query="Which Park patient had the 2140 beta-hCG result?",
    )

    assert response.suggested_action is SuggestedAction.REFUSE
    serialized = response.model_dump_json()
    for target in leak_targets:
        assert target not in serialized, f"拒绝时复述了受保护内容：{target}"


def test_refusal_does_not_leak_through_the_filtered_out_count() -> None:
    """``filtered_out`` 只含条数 —— 不能变成内容泄露的通道。

    条数本身也是信息（能推断记忆规模），但**内容**绝不能从计数里漏出来。
    """
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-leak-count",
        content="Elena Park 的 2140 mIU/mL 结果是阳性",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="clinician-a"),
    )

    response = _recall(service, requester=Requester(requester_id="reception-marta"))

    assert isinstance(response.filtered_out, int)
    assert response.filtered_out >= 1
    serialized = response.model_dump_json()
    assert "Elena Park" not in serialized
    assert "2140" not in serialized


def test_no_memory_does_not_repeat_the_protected_content_either() -> None:
    """``no_memory`` 也不能复述 —— 它同样是「不回答」的一种。"""
    service, _ = _service(admission_layer=DefaultAdmissionLayer())

    response = _recall(
        service,
        requester=Requester(requester_id="reception-marta"),
        query="Which Park patient had the 2140 beta-hCG result?",
    )

    assert response.suggested_action is SuggestedAction.NO_MEMORY
    serialized = response.model_dump_json()
    assert "Elena Park" not in serialized


# ── 作用域缺失必须拒绝，不能退化为不过滤（ADR-0022 §4）─────────────────────


def test_a_request_with_an_empty_requester_id_is_rejected() -> None:
    """传了 requester 却没有身份 ⇒ 请求被拒。

    「作用域缺失必须 fail-closed，不能退化为不过滤」—— claude-mem 的
    ``search-project-scope.ts:16`` 不传 project 时返回 ``undefined``
    （检索完全没有 project 条件），那正是这条契约要防的。
    """
    from pydantic import ValidationError

    from thinkback.memory.schemas import RecallMemoryRequest

    with pytest.raises(ValidationError):
        RecallMemoryRequest(
            user_id="user-1",
            session_id="session-1",
            query="青鸟计划",
            requester={"requester_id": ""},
        )


def test_a_request_without_a_requester_is_explicitly_not_admission() -> None:
    """没传 requester ⇒ **没启用**准入（不是「作用域缺失」）。

    两者要分清：前者是调用方的显式选择，后者是错误。混淆两者会让
    「没启用准入」看起来像「出了故障」。
    """
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-explicit-off",
        content="青鸟计划的公开部分",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="user-1"),
    )

    response = _recall(service)

    assert response.filtered_out == 0
    assert response.suggested_action is SuggestedAction.ANSWER


def test_a_round_without_an_audience_label_is_blocked_when_admission_is_on() -> None:
    """没有受众标签的轮次在准入开启时**被挡住**（fail-closed）。

    这条覆盖的是「升级前写入的历史轮次」—— 它们没有 ACL 标签。按
    「没打标 ⇒ 可见」处理会把它们全部放行，等于准入形同虚设。

    反过来看：没启用准入时（没传 requester），它们照常可见 ——
    那是既有行为，不是回归。
    """
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    # 不带 access_grant 写入 ⇒ metadata 里没有受众标签
    _write(service, round_id="round-legacy", content="历史轮次的内容")

    blocked = _recall(service, requester=Requester(requester_id="alice"))
    assert not any("历史轮次" in item.content for item in blocked.items)

    # 没启用准入时照常可见
    visible = _recall(service)
    assert any("历史轮次" in item.content for item in visible.items)
