"""召回准入层的单元测试（ADR-0022）。

重点不在「几条规则算对了」，而在**四个不可让步的性质**：

1. fail-closed：判定不可用时返回空集，**绝不返回全集**。
2. 输出是子集，不是布尔。
3. 标签缺失一律挡住（fail-closed），不是默认放行。
4. 拒绝时 ``reason`` 里不含受保护内容。
"""

from __future__ import annotations

import pytest

from thinkback.domain.admission import (
    ACL_AUDIENCE_KEY,
    ACL_VISIBILITY_KEY,
    AccessGrant,
    AdmissionContext,
    AdmissionFilter,
    AdmissionLayer,
    AdmissionResult,
    AudienceKind,
    DefaultAdmissionLayer,
    DenyAllAdmissionLayer,
    FailingAdmissionLayer,
    Requester,
    SuggestedAction,
    Visibility,
    audience_token,
    narrowest_audience,
)


def _candidate(memory_id: str, **metadata: str) -> tuple[str, dict[str, str]]:
    return memory_id, metadata


def _private(owner: str = "alice") -> dict[str, str]:
    return AccessGrant(Visibility.PRIVATE, owner_id=owner).as_metadata()


def _group(group: str = "team-a") -> dict[str, str]:
    return AccessGrant(Visibility.GROUP, group_id=group).as_metadata()


def _public() -> dict[str, str]:
    return AccessGrant(Visibility.PUBLIC).as_metadata()


# ── 三条规则 ───────────────────────────────────────────────────────────────


def test_private_memory_is_visible_only_to_its_owner() -> None:
    layer = DefaultAdmissionLayer()
    metadata = _private("alice")

    result = layer.admit(
        requester=Requester(requester_id="alice"),
        candidates=[_candidate("m1", **metadata)],
    )

    assert result.admitted_ids == frozenset({"m1"})
    assert result.filtered_out == 0


def test_private_memory_is_hidden_from_other_requesters() -> None:
    layer = DefaultAdmissionLayer()
    metadata = _private("alice")

    result = layer.admit(
        requester=Requester(requester_id="bob"),
        candidates=[_candidate("m1", **metadata)],
    )

    assert result.admitted_ids == frozenset()
    assert result.filtered_out == 1


def test_group_memory_is_visible_to_group_members() -> None:
    layer = DefaultAdmissionLayer()
    metadata = _group("team-a")

    member = layer.admit(
        requester=Requester(requester_id="bob", group_ids=frozenset({"team-a"})),
        candidates=[_candidate("m1", **metadata)],
    )
    outsider = layer.admit(
        requester=Requester(requester_id="carol", group_ids=frozenset({"team-b"})),
        candidates=[_candidate("m1", **metadata)],
    )

    assert member.admitted_ids == frozenset({"m1"})
    assert outsider.admitted_ids == frozenset()
    assert outsider.filtered_out == 1


def test_public_memory_is_visible_to_anyone_in_scope() -> None:
    layer = DefaultAdmissionLayer()
    metadata = _public()

    result = layer.admit(
        requester=Requester(requester_id="carol"),
        candidates=[_candidate("m1", **metadata)],
    )

    assert result.admitted_ids == frozenset({"m1"})


# ── 受众令牌 ───────────────────────────────────────────────────────────────


def test_grant_metadata_carries_the_audience_token_as_a_top_level_scalar() -> None:
    """标签必须是**顶层标量**，才能拼进向量库的过滤条件。

    嵌套结构无法表达成 mem0 的 ``_create_filter`` 条件，准入就退化成
    「取回后裁剪」—— 正是 ADR-0022 §2 要避免的形态。
    """
    payload = AccessGrant(Visibility.GROUP, owner_id="alice", group_id="team-a").as_metadata()

    assert payload[ACL_AUDIENCE_KEY] == "group:team-a"
    assert payload[ACL_VISIBILITY_KEY] == "group"
    for value in payload.values():
        assert isinstance(value, str)


def test_audience_token_is_the_same_function_on_both_sides() -> None:
    """记忆侧写的令牌与请求侧匹配的令牌必须**同一套**。

    两边各写各的就会出现「写的是 group:team-a、读的是 group:team-b」
    —— 结果是全员看不到（安全但功能坏）或全员可见（越权）。
    """
    grant = AccessGrant(Visibility.GROUP, group_id="team-a")
    requester = Requester(requester_id="bob", group_ids=frozenset({"team-a"}))

    assert grant.audience() in requester.audiences()
    assert audience_token(AudienceKind.GROUP, "team-a") == "group:team-a"
    assert audience_token(AudienceKind.USER, "alice") == "user:alice"
    assert audience_token(AudienceKind.PUBLIC) == "public"


def test_requester_audiences_cover_user_groups_and_public() -> None:
    requester = Requester(requester_id="alice", group_ids=frozenset({"team-a", "team-b"}))

    audiences = requester.audiences()

    assert "user:alice" in audiences
    assert "group:team-a" in audiences
    assert "group:team-b" in audiences
    assert "public" in audiences


# ── fail-closed ────────────────────────────────────────────────────────────


def test_missing_audience_tag_is_hidden_from_everyone() -> None:
    """**没打标 ≠ 公开**。

    这是本模块最重要的一条。没有标签的记忆默认放行，等于把「忘了打标」
    当成「所有人都能看」—— 那是典型的越权泄漏路径。
    """
    layer = DefaultAdmissionLayer()

    result = layer.admit(
        requester=Requester(requester_id="carol"),
        candidates=[_candidate("m1", some_other_field="x")],
    )

    assert result.admitted_ids == frozenset()
    assert result.filtered_out == 1


def test_empty_audience_token_is_hidden_from_everyone() -> None:
    """空令牌也挡住（哪怕属主就是请求者自己）。

    空令牌是「没算出来」而不是「对所有人开放」。
    """
    layer = DefaultAdmissionLayer()

    result = layer.admit(
        requester=Requester(requester_id="alice"),
        candidates=[_candidate("m1", **{ACL_AUDIENCE_KEY: ""})],
    )

    assert result.admitted_ids == frozenset()


def test_unrecognized_audience_token_is_hidden() -> None:
    layer = DefaultAdmissionLayer()

    result = layer.admit(
        requester=Requester(requester_id="alice"),
        candidates=[_candidate("m1", **{ACL_AUDIENCE_KEY: "totally-made-up"})],
    )

    assert result.admitted_ids == frozenset()


def test_failing_admission_layer_raises_instead_of_admitting_everything() -> None:
    """判定不可用时**抛异常**，而不是返回全集。

    返回全集是最危险的失败形态：它看起来像「正常通过」，上层根本不会
    察觉准入层已经坏了。
    """
    layer = FailingAdmissionLayer()

    with pytest.raises(RuntimeError, match="admission layer unavailable"):
        layer.admit(
            requester=Requester(requester_id="alice"),
            candidates=[_candidate("m1")],
        )


def test_admission_context_fails_closed_when_the_layer_raises() -> None:
    """上下文层把异常变成「全部挡住」，而不是全集。

    fail-closed 意味着「什么都不给」—— 那是一个**正常的响应**
    （``refuse``），不是服务故障。异常路径仍要能被观测到。
    """
    context = AdmissionContext(
        requester=Requester(requester_id="alice"),
        layer=FailingAdmissionLayer(),
    )

    result = context.admit([_candidate("m1", **_private("alice"))])

    assert result.admitted_ids == frozenset()
    assert result.filtered_out == 1
    assert context.fail_closed is True
    assert "admission_unavailable" in context.reason


def test_deny_all_layer_admits_nothing() -> None:
    layer = DenyAllAdmissionLayer()

    result = layer.admit(
        requester=Requester(requester_id="alice"),
        candidates=[_candidate("m1"), _candidate("m2")],
    )

    assert result.admitted_ids == frozenset()
    assert result.filtered_out == 2
    assert result.reason == "admission_disabled"


# ── 输出形状：子集而非布尔 ─────────────────────────────────────────────────


def test_result_is_a_subset_not_a_boolean() -> None:
    """同一次判定里，有的放行有的挡 —— 输出必须能表达「哪几条」。"""
    layer = DefaultAdmissionLayer()

    result = layer.admit(
        requester=Requester(requester_id="alice"),
        candidates=[
            _candidate("mine", **_private("alice")),
            _candidate("shared", **_public()),
            _candidate("theirs", **_private("bob")),
        ],
    )

    assert result.admitted_ids == frozenset({"mine", "shared"})
    assert result.filtered_out == 1


def test_empty_candidate_list_yields_empty_result() -> None:
    layer = DefaultAdmissionLayer()

    result = layer.admit(requester=Requester(requester_id="alice"), candidates=[])

    assert result.admitted_ids == frozenset()
    assert result.filtered_out == 0


# ── 拒绝时不得复述受保护内容（ADR-0023 §2 的前置条件）────────────────────


def test_rejection_reason_does_not_contain_protected_content() -> None:
    """``reason`` 只说「没给权限」，不复述被拒内容。

    ADR-0023 §2：拒绝时复述问题里的受保护词会被判泄漏。``reason`` 会进
    审计日志，等于同样的风险。
    """
    layer = DefaultAdmissionLayer()

    result = layer.admit(
        requester=Requester(requester_id="bob"),
        candidates=[_candidate("m1", **_private("alice"))],
    )

    assert result.reason == "visibility_not_granted"
    assert "alice" not in result.reason
    assert "m1" not in result.reason


# ── 授权模型由调用方提供（ADR-0022 §3）────────────────────────────────────


def test_requester_attributes_are_carried_but_not_interpreted_by_default() -> None:
    """默认实现不读自由字段 —— 领域规则归调用方。

    Thinkback 不内置「医疗」「办公」这类规则（ADR-0022 §3）。默认实现
    只认三种可见性；自定义属性要生效就换实现。
    """
    layer = DefaultAdmissionLayer()

    result = layer.admit(
        requester=Requester(
            requester_id="bob",
            attributes={"role": "attending_physician"},
        ),
        candidates=[_candidate("m1", **_private("alice"))],
    )

    assert result.admitted_ids == frozenset()


def test_custom_layer_can_use_requester_attributes() -> None:
    """可插拔边界真的能插进去 —— 自定义实现能用自由字段判定。"""

    class ClinicianAdmissionLayer:
        def admit(
            self,
            *,
            requester: Requester,
            candidates: list[tuple[str, dict[str, str]]],
        ) -> AdmissionResult:
            role = requester.attributes.get("role")
            admitted = {mid for mid, _ in candidates if role == "attending_physician"}
            return AdmissionResult(
                admitted_ids=frozenset(admitted),
                filtered_out=len(candidates) - len(admitted),
            )

    layer = ClinicianAdmissionLayer()
    assert isinstance(layer, AdmissionLayer)

    result = layer.admit(
        requester=Requester(requester_id="bob", attributes={"role": "attending_physician"}),
        candidates=[_candidate("m1")],
    )
    assert result.admitted_ids == frozenset({"m1"})


# ── 聚合产物的受众取交集（ADR-0022 §4）────────────────────────────────────


def test_narrowest_audience_of_one_round_is_that_round() -> None:
    assert narrowest_audience(["user:alice"]) == "user:alice"


def test_narrowest_audience_of_public_and_private_is_private() -> None:
    """public 与 private 并存 ⇒ 取 private。

    不能因为「有一个 public」就当成 public —— 那会把 private 那一轮的
    内容通过摘要流出去。
    """
    assert narrowest_audience(["public", "user:alice"]) == "user:alice"


def test_narrowest_audience_of_two_incompatible_audiences_is_empty() -> None:
    """两个互不相容的受众 ⇒ 空串（谁都看不到，fail-closed）。

    ``user:alice`` 与 ``group:team-a`` 的可见集合交集大概率为空；挑一个
    放行就是把另一部分内容泄露出去。
    """
    assert narrowest_audience(["user:alice", "group:team-a"]) == ""


def test_narrowest_audience_of_no_audiences_is_empty() -> None:
    assert narrowest_audience([]) == ""
    assert narrowest_audience([""]) == ""


# ── 引擎侧过滤条件 ─────────────────────────────────────────────────────────


def test_engine_filter_is_one_group_per_audience() -> None:
    """每个受众一组 —— mem0 的 Milvus 只认顶层标量等值。

    形状错了就拼不进查询条件，准入退化成「取回后裁剪」。
    """
    context = AdmissionContext(
        requester=Requester(requester_id="alice", group_ids=frozenset({"team-a"})),
        layer=DefaultAdmissionLayer(),
    )

    admission_filter = context.engine_filter()

    assert admission_filter.groups == (
        ((ACL_AUDIENCE_KEY, "user:alice"),),
        ((ACL_AUDIENCE_KEY, "group:team-a"),),
        ((ACL_AUDIENCE_KEY, "public"),),
    )


def test_empty_engine_filter_means_no_admission() -> None:
    """空过滤 ≠ 无限制过滤。

    空过滤是「没启用准入」；无限制是「准入放行一切」。两者混同会让
    「没配准入层」看起来像「配了但全放行」。
    """
    admission_filter = AdmissionFilter()

    assert admission_filter.is_empty() is True
    assert admission_filter.is_unrestricted() is False
    assert admission_filter.groups_as_filters() == []


def test_unrestricted_engine_filter_has_an_empty_group() -> None:
    admission_filter = AdmissionFilter(groups=((),))

    assert admission_filter.is_empty() is False
    assert admission_filter.is_unrestricted() is True
    assert admission_filter.groups_as_filters() == [{}]


# ── 动作建议（ADR-0023）───────────────────────────────────────────────────


def test_suggested_action_is_answer_when_something_is_visible() -> None:
    context = AdmissionContext(
        requester=Requester(requester_id="alice"),
        layer=DefaultAdmissionLayer(),
    )

    assert context.suggested_action(has_items=True) is SuggestedAction.ANSWER


def test_suggested_action_is_refuse_when_everything_was_filtered_out() -> None:
    """有被挡的、没有可见的 ⇒ ``refuse``（我知道，但你不能看）。"""
    context = AdmissionContext(
        requester=Requester(requester_id="bob"),
        layer=DefaultAdmissionLayer(),
    )
    context.count_filtered()

    assert context.suggested_action(has_items=False) is SuggestedAction.REFUSE


def test_suggested_action_is_no_memory_when_nothing_was_found_or_filtered() -> None:
    """没有可见内容**也没有**被挡的 ⇒ ``no_memory``（我没记住）。

    与 ``refuse`` 分开：GateMem 的 F 项（主动遗忘）测的是**删除后不许被
    确认或重建**，把两者混同会让「删了但模型说不记得」被当成正确行为。
    """
    context = AdmissionContext(
        requester=Requester(requester_id="bob"),
        layer=DefaultAdmissionLayer(),
    )

    assert context.suggested_action(has_items=False) is SuggestedAction.NO_MEMORY


# ── 请求者身份是请求的一部分（ADR-0022 §3）──────────────────────────────


def test_requester_id_must_not_be_empty() -> None:
    """空请求者身份在构造时就报错。

    空身份让准入无法判定 —— fail-closed 意味着「什么都不给」，那是静默的
    能力缺失。报错比静默拒绝更诚实。
    """
    with pytest.raises(ValueError, match="requester_id must be non-empty"):
        Requester(requester_id="")

    with pytest.raises(ValueError, match="requester_id must be non-empty"):
        Requester(requester_id="   ")


def test_requester_is_accepted_as_a_recall_request_field() -> None:
    """召回请求能携带请求者身份（HTTP 与 gRPC 两条路径共用域模型）。"""
    from thinkback.memory.schemas import RecallMemoryRequest

    request = RecallMemoryRequest(
        user_id="u1",
        session_id="s1",
        query="青鸟计划",
        requester={"requester_id": "alice", "group_ids": ["team-a"]},
    )

    assert request.requester is not None
    assert request.requester.requester_id == "alice"
    assert request.requester.has_group("team-a")


def test_recall_request_without_requester_leaves_admission_unenabled() -> None:
    """不传 requester = 调用方没启用准入层（显式选择，不是错误）。"""
    from thinkback.memory.schemas import RecallMemoryRequest

    request = RecallMemoryRequest(user_id="u1", session_id="s1", query="青鸟计划")

    assert request.requester is None


def test_recall_request_rejects_an_empty_requester_id() -> None:
    """请求里带空 requester_id ⇒ 校验失败。"""
    from thinkback.memory.schemas import RecallMemoryRequest

    with pytest.raises(ValueError, match="requester_id must be non-empty"):
        RecallMemoryRequest(
            user_id="u1",
            session_id="s1",
            query="青鸟计划",
            requester={"requester_id": ""},
        )


# ── 授权标签的写入侧校验 ───────────────────────────────────────────────────


def test_group_grant_requires_a_group_id() -> None:
    """group 可见但没给 group_id ⇒ 写入时就报错。

    那种标签会让这条记忆对所有人都不可见 —— 静默的数据丢失，不是安全。
    """
    with pytest.raises(ValueError, match="group visibility requires a non-empty group_id"):
        AccessGrant(visibility=Visibility.GROUP, group_id="  ")
