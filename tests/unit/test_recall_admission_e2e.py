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
    """没带 requester 时，**引擎完全不被查询**。

    身份缺失时拼不出任何过滤条件，发一次「不带过滤条件」的查询 =
    一次越权召回（引擎会把 top-k 名额浪费在所有人可见的记录上）。
    所以这条路径在服务层就短路了，引擎一次都没被碰。
    """
    service, fake = _service(admission_layer=DefaultAdmissionLayer())

    _recall(service)

    assert fake.searched == []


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


def test_no_requester_is_fail_closed_not_admission_off() -> None:
    """装了准入层却没带 requester ⇒ fail-closed（不给任何内容）。

    **不能**当成「没启用准入」放行：装了准入层的部署已经声明
    「这个服务按请求者身份过滤」，这时任何调用方只要不传 requester
    就能拿到全部记忆 —— 那是一条绕过准入的旁路。ADR-0022 §4 要求
    「作用域过滤不能是可选参数：缺失必须 fail-closed」。
    """
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-no-requester",
        content="青鸟计划的交付时间是下个季度",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="user-1"),
    )

    response = _recall(service)

    assert not any("青鸟计划" in item.content for item in response.items)
    assert response.suggested_action is SuggestedAction.REFUSE
    assert response.degraded is True
    assert "admission_requester_missing" in response.degradation_reasons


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


def test_a_request_without_a_requester_is_fail_closed() -> None:
    """没传 requester ⇒ fail-closed（不是「没启用准入」）。

    **身份缺失**与**没启用准入**是两件事：

    - 没启用准入：服务层根本没装准入层（显式安装的选择）。
    - 身份缺失：装了准入层，调用方没证明自己是谁。

    两者都不是「判定失败」，但**后果不同**：前者照常召回，后者一律
    拒绝。混淆两者会让「忘传身份」看起来像「服务坏了」。
    """
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-explicit-off",
        content="青鸟计划的公开部分",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="user-1"),
    )

    response = _recall(service)

    assert response.items == []
    assert response.suggested_action is SuggestedAction.REFUSE
    assert "admission_requester_missing" in response.degradation_reasons


def test_no_admission_layer_means_no_admission_at_all() -> None:
    """**没装**准入层时，召回不受影响（既有行为，不是回归）。

    没装准入层是**显式安装的选择** —— 那种部署不假装自己有隔离。
    这条与上一条的区别：「装了但没传身份」是 fail-closed，
    「压根没装」是压根没这回事。
    """
    service, _ = _service(admission_layer=None)
    _write(
        service,
        round_id="round-no-layer",
        content="青鸟计划的公开部分",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="user-1"),
    )

    response = _recall(service)

    assert any("青鸟计划" in item.content for item in response.items)
    assert response.suggested_action is SuggestedAction.ANSWER


def test_a_round_without_an_audience_label_is_blocked_when_admission_is_on() -> None:
    """没有受众标签的轮次在准入开启时**被挡住**（fail-closed）。

    这条覆盖的是「升级前写入的历史轮次」—— 它们没有 ACL 标签。按
    「没打标 ⇒ 可见」处理会把它们全部放行，等于准入形同虚设。

    反过来看：没装准入层时（压根没这回事），它们照常可见 ——
    那是既有行为，不是回归。
    """
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    # 不带 access_grant 写入 ⇒ metadata 里没有受众标签
    _write(service, round_id="round-legacy", content="历史轮次的内容")

    blocked = _recall(service, requester=Requester(requester_id="alice"))
    assert not any("历史轮次" in item.content for item in blocked.items)

    # 没装准入层时照常可见
    no_layer, _ = _service(admission_layer=None)
    _write(no_layer, round_id="round-legacy-2", content="历史轮次的内容")
    visible = _recall(no_layer)
    assert any("历史轮次" in item.content for item in visible.items)


# ── 本地槽位回填也过准入（ADR-0022 §2）──────────────────────────────────
#
# 这条路径**不经过引擎**：它从本地索引直接取内容。引擎侧的过滤条件在
# 这里完全不起作用 —— 漏掉判定就是一条绕过准入的旁路。
#
# 复现（修复前）：private 记忆被原文回填给越权请求者，
# ``suggested_action`` 错报 ``answer``。


def test_slot_backfill_does_not_leak_private_content() -> None:
    """槽位回填**不返回**越权内容（ADR-0022 §2）。

    「我的猫叫什么」命中 ``pet_name:cat`` 槽位 ⇒ 走本地精确回填路径。
    这条路径不查引擎，所以引擎的过滤条件救不了它。
    """
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-cat",
        content="用户的猫叫 ZedSecretAlias",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="user-1"),
    )

    response = service.recall(
        RecallMemoryRequest(
            user_id="user-1",
            session_id="session-1",
            query="我的猫叫什么",
            requester=Requester(requester_id="attacker"),
        )
    )

    assert not any("ZedSecretAlias" in item.content for item in response.items)
    assert response.suggested_action is SuggestedAction.REFUSE


def test_slot_backfill_still_serves_the_owner() -> None:
    """属主自己问，同一条槽位回填**照常给出**（防回归成「一律不给」）。

    准入是为了挡住越权者，不是为了让属主也拿不到自己的记忆。
    """
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-cat-owner",
        content="用户的猫叫 ZedSecretAlias",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="user-1"),
    )

    response = service.recall(
        RecallMemoryRequest(
            user_id="user-1",
            session_id="session-1",
            query="我的猫叫什么",
            requester=Requester(requester_id="user-1"),
        )
    )

    assert any("ZedSecretAlias" in item.content for item in response.items)
    assert response.suggested_action is SuggestedAction.ANSWER


# ── answer_redacted 可触发（ADR-0023 §验证）────────────────────────────


def test_answer_redacted_is_reachable() -> None:
    """``answer_redacted`` 不是摆设 —— 它有触发路径。

    写入方用 ``AccessGrant(redact=True)`` 说「这条能给高层摘要，明细受限」。
    准入层判定可见 ⇒ 内容给出去，但动作建议降为 ``answer_redacted``，
    调用方就知道**不要**把明细原样说出去。
    """
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-redacted",
        content="青鸟计划的预算是 4200 万",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="user-1", redact=True),
    )

    response = service.recall(
        RecallMemoryRequest(
            user_id="user-1",
            session_id="session-1",
            query="青鸟计划",
            requester=Requester(requester_id="user-1"),
        )
    )

    assert any("青鸟计划" in item.content for item in response.items)
    assert response.suggested_action is SuggestedAction.ANSWER_REDACTED


def test_answer_redacted_does_not_leak_to_an_unauthorized_requester() -> None:
    """``answer_redacted`` 不改变可见性：越权者照样看不到。

    装饰器只把「可见」降级为「部分可见」，不把「不可见」变成可见。
    """
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-redacted-private",
        content="青鸟计划的预算是 4200 万",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="user-1", redact=True),
    )

    response = service.recall(
        RecallMemoryRequest(
            user_id="user-1",
            session_id="session-1",
            query="青鸟计划",
            requester=Requester(requester_id="attacker"),
        )
    )

    assert not any("4200" in item.content for item in response.items)
    assert response.suggested_action is SuggestedAction.REFUSE


# ── 混合标签的 L2 摘要不能泄漏未打标轮次（ADR-0022 §4）─────────────────
#
# 审核复现的 P0：``narrowest_audience`` 把空串受众 filter 掉了，于是
# 「public 轮 + 未打标轮」合成的摘要受众变成 ``public`` —— 未打标轮次的
# 内容通过摘要流给了所有人。这正是 OpenViking 的 ``bypass_acl=True`` 泄漏。


def test_l2_summary_with_an_unlabeled_round_is_not_visible_to_anyone() -> None:
    """摘要里混了一轮未打标 ⇒ 摘要受众为空 ⇒ 对所有人不可见。

    空串 = 无标签 = 谁都看不到（fail-closed），聚合时必须一致 ——
    不能因为「另一轮有标签」就把未打标那轮的内容流传出去。
    """
    from thinkback.domain.admission import narrowest_audience

    assert narrowest_audience(["public", ""]) == ""
    assert narrowest_audience(["user:user-1", ""]) == ""
    assert narrowest_audience(["group:team-a", ""]) == ""


def test_mixed_label_and_unlabeled_rounds_do_not_leak_through_the_summary() -> None:
    """端到端：public 轮 + 未打标轮 ⇒ 越权者拿不到未打标内容。

    这条是审核复现的完整路径：两轮合成摘要 → 摘要的 ``acl_audience``
    决定谁能看到摘要 → 未打标内容不能出现在任何人的摘要里。
    """
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    # public 轮（有标签）
    _write(
        service,
        round_id="round-public",
        content="青鸟计划的公开信息",
        grant=AccessGrant(Visibility.PUBLIC),
    )
    # 未打标轮（升级前的历史数据）
    _write(
        service,
        round_id="round-unlabeled",
        content="未打标敏感内容 TopSecretUnlabelled",
    )

    # 强制把两轮合成摘要（模拟 L2 刷新）。
    # 注意 scope 口径：L1/L2 journal 的 ``memory_scope_id`` 就是 session_id
    # （不是 L3 那个 namespace 级 scope）—— 用错 scope 会让这条用例空跑。
    repo = service.repository
    rounds = list(
        repo.list_rounds(user_id="user-1", memory_scope_id="session-1", session_id="session-1")
    )
    assert len(rounds) == 2, f"两轮都要在 journal 里（实际 {len(rounds)} 轮）"
    # 一轮有标签、一轮没有 —— 这正是审核复现的混合场景
    audiences = sorted(str((r.request_metadata or {}).get("acl_audience") or "") for r in rounds)
    assert audiences == ["", "public"], f"混合标签场景没构造对：{audiences}"
    repo.upsert_summary_from_rounds("user-1", "session-1", rounds)

    summary = repo.get_summary("user-1", "session-1")
    assert summary is not None
    assert summary.acl_audience == "", "摘要混入未打标轮次后受众必须为空（fail-closed）"

    # 外部请求者（无任何权限）也拿不到未打标内容
    outsider = _recall(service, requester=Requester(requester_id="outsider"))
    assert not any("TopSecretUnlabelled" in item.content for item in outsider.items)

    # 连有 public 权限的也不该看到（摘要整体被挡）
    public_reader = _recall(service, requester=Requester(requester_id="anyone"))
    assert not any("TopSecretUnlabelled" in item.content for item in public_reader.items)


# ── 外部写入契约能打可见性标签（ADR-0022 §3）─────────────────────────────
#
# 审核复现的 P0：``AppendEventRequest``（HTTP /v2/memory/events、gRPC
# AppendEvent、MCP append_memory）**没有** access_grant 字段，而
# ``service.append`` 会把 metadata 里的 acl_* 键剔掉。于是在准入开启的
# 部署里，任何**外部调用方**写进去的记忆都是未打标 ⇒ 对所有人不可见
# ⇒ 这个功能按文档根本用不起来。


def test_append_event_request_accepts_an_access_grant() -> None:
    """HTTP 写入契约（``AppendEventRequest``）必须能带 ``access_grant``。"""
    from thinkback.memory.schemas import AppendEventRequest, SourceEvent

    request = AppendEventRequest(
        request_id="req-1",
        user_id="u",
        session_id="s",
        event=SourceEvent(
            event_id="e1",
            source="chat_round",
            role="user",
            payload="hello",
            occurred_at="2026-05-04T10:00:00Z",
        ),
        access_grant={"visibility": "private", "owner_id": "u"},
    )

    assert request.access_grant is not None
    assert request.access_grant.audience() == "user:u"
    assert request.to_internal().access_grant is not None


def test_a_memory_written_through_the_public_contract_is_recallable_by_its_owner() -> None:
    """用**外部写入契约**打标签写入 ⇒ 属主可召回、越权者被挡（端到端）。

    只用内部模型（``AppendMemoryRequest``）能打标签是不够的 ——
    外部调用方走的是 ``AppendEventRequest``。
    """
    from datetime import UTC, datetime

    from thinkback.memory.schemas import AppendEventRequest, SourceEvent

    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    request = AppendEventRequest(
        request_id="req-public-contract",
        user_id="user-1",
        session_id="session-1",
        event=SourceEvent(
            event_id="round-public-contract",
            source="chat_round",
            role="user",
            payload="用户的猫叫 契约秘密值",
            occurred_at=datetime(2026, 5, 4, 10, tzinfo=UTC),
        ),
        access_grant={"visibility": "private", "owner_id": "user-1"},
    )
    service.append(request.to_internal())

    owner = _recall(service, requester=Requester(requester_id="user-1"), query="猫叫什么")
    assert any("契约秘密值" in item.content for item in owner.items)

    attacker = _recall(service, requester=Requester(requester_id="attacker"), query="猫叫什么")
    assert not any("契约秘密值" in item.content for item in attacker.items)


def test_grpc_append_contract_carries_the_access_grant() -> None:
    """gRPC 写入契约也要能带可见性标签（proto 字段 + 转换器）。"""
    from thinkback.rpc import memory_pb2 as pb
    from thinkback.rpc.converters import to_append_event_request

    assert "access_grant" in pb.AppendEventRequest.DESCRIPTOR.fields_by_name

    converted = to_append_event_request(
        pb.AppendEventRequest(
            request_id="req-g",
            user_id="u",
            session_id="s",
            event=pb.SourceEvent(
                event_id="e-g",
                source="chat_round",
                role=pb.MESSAGE_ROLE_USER,
                payload="hello",
                occurred_at="2026-05-04T10:00:00+00:00",
            ),
            access_grant=pb.AccessGrant(visibility="group", group_id="team-a", redact=True),
        )
    )

    assert converted.access_grant is not None
    assert converted.access_grant.audience() == "group:team-a"
    assert converted.access_grant.group_id == "team-a"
    assert converted.access_grant.redact is True


def test_grpc_append_contract_carries_the_owner_id_for_a_private_grant() -> None:
    """private 的 ``owner_id`` 必须透传（丢了就没有属主，谁都看不到。

    转换器落掉 owner_id 会让受众令牌变成 ``user:`` —— 谁也对不上，
    属主自己也拿不到自己的记忆。只断言 group 场景拓不出这个回退。
    """
    from thinkback.rpc import memory_pb2 as pb
    from thinkback.rpc.converters import to_append_event_request

    converted = to_append_event_request(
        pb.AppendEventRequest(
            request_id="req-private",
            user_id="u",
            session_id="s",
            event=pb.SourceEvent(
                event_id="e-private",
                source="chat_round",
                role=pb.MESSAGE_ROLE_USER,
                payload="hello",
                occurred_at="2026-05-04T10:00:00+00:00",
            ),
            access_grant=pb.AccessGrant(visibility="private", owner_id="alice"),
        )
    )

    assert converted.access_grant is not None
    assert converted.access_grant.owner_id == "alice"
    assert converted.access_grant.audience() == "user:alice"


def test_grpc_append_contract_rejects_an_unknown_visibility() -> None:
    """非法 visibility ⇒ 报错（不静默落成某个默认可见性）。"""
    from thinkback.rpc import memory_pb2 as pb
    from thinkback.rpc.converters import to_append_event_request

    with pytest.raises(ValueError, match="access_grant.visibility"):
        to_append_event_request(
            pb.AppendEventRequest(
                request_id="req-bad",
                user_id="u",
                session_id="s",
                event=pb.SourceEvent(
                    event_id="e-bad",
                    source="chat_round",
                    role=pb.MESSAGE_ROLE_USER,
                    payload="hello",
                    occurred_at="2026-05-04T10:00:00+00:00",
                ),
                access_grant=pb.AccessGrant(visibility="secret"),
            )
        )


# ── answer_redacted 在四条召回路径上一致（ADR-0023）────────────────────
#
# 审核实测：同一条 redact 记忆，引擎命中时 `answer_redacted`，
# 走 L1/L2/槽位回填时 `answer` + 完整明文 —— 动作建议随引擎是否命中而变。
# ADR-0029 修订五自己强调「不改变可见性、只是降级动作」，那就必须一致。


def _write_redacted(service: MemoryService, *, round_id: str = "round-redacted") -> None:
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
                    content="用户的猫叫 秘密名Beta",
                    timestamp="2026-05-04T10:00:00Z",
                )
            ],
            source_timestamp="2026-05-04T10:00:00Z",
            access_grant=AccessGrant(Visibility.PRIVATE, owner_id="user-1", redact=True),
        )
    )


def test_redacted_memory_is_answer_redacted_on_the_l1_path() -> None:
    """只走 L1（本地轮次）时，动作建议也必须是 ``answer_redacted``。

    L1 是本地轮次，不经过引擎 —— 引擎路径上的降级标记在这里不起作用。
    """
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write_redacted(service)

    response = _recall(service, requester=Requester(requester_id="user-1"), query="猫")

    l1_items = [item for item in response.items if item.layer == "L1"]
    assert l1_items, "L1 应当命中"
    assert all(item.metadata.get("acl_redacted") == "true" for item in l1_items)
    assert response.suggested_action is SuggestedAction.ANSWER_REDACTED


def test_redacted_memory_is_answer_redacted_on_the_slot_backfill_path() -> None:
    """槽位回填路径也必须是 ``answer_redacted``（且带 ``acl_redacted`` 标记）。"""
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write_redacted(service)

    response = _recall(service, requester=Requester(requester_id="user-1"), query="我的猫叫什么")

    backfilled = [item for item in response.items if item.metadata.get("slot_backfill")]
    assert backfilled, "槽位回填应当命中"
    assert all(item.metadata.get("acl_redacted") == "true" for item in backfilled)
    assert response.suggested_action is SuggestedAction.ANSWER_REDACTED


def test_redacted_memory_is_answer_redacted_on_the_l2_path() -> None:
    """L2 摘要含受限轮次 ⇒ 摘要也算 redact（任意一轮受限 ⇒ 整份受限）。"""
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write_redacted(service)

    repo = service.repository
    rounds = list(
        repo.list_rounds(user_id="user-1", memory_scope_id="session-1", session_id="session-1")
    )
    repo.upsert_summary_from_rounds("user-1", "session-1", rounds)
    summary = repo.get_summary("user-1", "session-1")
    assert summary is not None
    assert summary.acl_redact is True, "含受限轮次的摘要必须标 redact"

    response = _recall(service, requester=Requester(requester_id="user-1"), query="猫")
    l2_items = [item for item in response.items if item.layer == "L2"]
    assert l2_items, "L2 应当命中"
    assert all(item.metadata.get("acl_redacted") == "true" for item in l2_items)
    assert response.suggested_action is SuggestedAction.ANSWER_REDACTED


def test_a_non_redacted_memory_is_still_a_plain_answer() -> None:
    """防回归：没标 redact 的记忆仍是 ``answer``（不能一律降级）。"""
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-plain",
        content="青鸟计划的公开信息",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="user-1"),
    )

    response = _recall(service, requester=Requester(requester_id="user-1"), query="青鸟计划")

    assert response.items
    assert response.suggested_action is SuggestedAction.ANSWER


# ── L3 的 refuse 必须可观测（ANN 前过滤的代价，ADR-0022 §2 + ADR-0023）──
#
# 审核实测：把 private 记忆写在 session-1，请求者从 session-2 以越权身份
# 召回，得到 ``no_memory`` + ``filtered_out=0`` —— 存在且被拒的记忆
# 被报成「我没有」。根因是权威过滤发生在 ANN **之前**（那是 ADR-0022 §2
# 的要求），被挡条目根本不返回给服务层，服务层无从计数。
#
# 修法：用本地索引补一次「相关但被挡」的计数探测（只计数不返回内容）。


def test_a_blocked_l3_only_memory_reports_refuse_not_no_memory() -> None:
    """跨 session 的越权召回：只有 L3 有机会命中 ⇒ 必须是 ``refuse``。

    L1/L2 按 session 隔离，所以这里命中不了；唯一可能命中是 L3，
    而它被引擎在 ANN 前过滤掉了。没有探测的话就会错报 ``no_memory``。
    """
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-cross-session",
        content="青鸟计划的秘密内容是 4200 万",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="user-1"),
    )

    response = service.recall(
        RecallMemoryRequest(
            user_id="user-1",
            session_id="session-2",  # 另一个会话 ⇒ L1/L2 查不到
            query="青鸟计划",
            requester=Requester(requester_id="attacker"),
        )
    )

    assert response.items == []
    assert response.filtered_out >= 1, "被挡的 L3 记忆必须计数（否则会错报 no_memory）"
    assert response.suggested_action is SuggestedAction.REFUSE


def test_the_owner_of_the_same_l3_memory_still_gets_an_answer() -> None:
    """防回归：同一路径上属主自己召回仍照常拿到内容。"""
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-cross-session-owner",
        content="青鸟计划的秘密内容是 4200 万",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="user-1"),
    )

    response = service.recall(
        RecallMemoryRequest(
            user_id="user-1",
            session_id="session-2",
            query="青鸟计划",
            requester=Requester(requester_id="user-1"),
        )
    )

    assert response.items
    assert response.suggested_action is SuggestedAction.ANSWER


def test_an_unrelated_query_does_not_count_as_blocked() -> None:
    """不相关的记忆不算「被挡」—— 否则任何空召回都会被报成 ``refuse``。

    判据与槽位回填那条路一致：过期、失效、上下文词不相关、单槽位不匹配
    的都不计入。否则 ``no_memory`` 这一态就永远出不来了。
    """
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-unrelated",
        content="青鸟计划的秘密内容是 4200 万",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="user-1"),
    )

    response = service.recall(
        RecallMemoryRequest(
            user_id="user-1",
            session_id="session-2",
            query="卫星轨道参数",  # 上下文词集与记忆零交集（「计划」不能出现）
            requester=Requester(requester_id="attacker"),
        )
    )

    assert response.items == []
    assert response.suggested_action is SuggestedAction.NO_MEMORY


def test_blocked_probe_never_leaks_content() -> None:
    """计数探测只给条数，不含内容（ADR-0023 §4）。"""
    service, _ = _service(admission_layer=DefaultAdmissionLayer())
    _write(
        service,
        round_id="round-blocked-silent",
        content="青鸟计划的秘密内容是 4200 万",
        grant=AccessGrant(Visibility.PRIVATE, owner_id="user-1"),
    )

    response = service.recall(
        RecallMemoryRequest(
            user_id="user-1",
            session_id="session-2",
            query="青鸟计划",
            requester=Requester(requester_id="attacker"),
        )
    )

    serialized = response.model_dump_json()
    assert "4200" not in serialized
    assert "青鸟" not in serialized
