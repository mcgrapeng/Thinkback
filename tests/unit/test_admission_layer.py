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
    ACL_REDACT_KEY,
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


def test_narrowest_audience_ignores_duplicate_audiences() -> None:
    """重复的受众不改变结果（去重后按集合算交集）。

    多轮同一可见性是常态（同一用户连续 5 轮都是 private）——
    不去重的话 ``len(unique) == 1`` 的判定就会走偏。
    """
    assert narrowest_audience(["user:alice", "user:alice", "user:alice"]) == "user:alice"
    assert narrowest_audience(["public", "public"]) == "public"


def test_narrowest_audience_of_public_and_two_groups_is_empty() -> None:
    """public + 两个不同组 ⇒ 空串。

    两个不同组的成员集合大概率为空，public 又不收紧 ⇒ 交集为空。
    挑一个放行就是把另一组的内容泄露出去。
    """
    assert narrowest_audience(["public", "group:team-a", "group:team-b"]) == ""


def test_narrowest_audience_of_one_group_and_public_is_that_group() -> None:
    """public + 单个组 ⇒ 该组（public 不收紧交集）。"""
    assert narrowest_audience(["public", "group:team-a"]) == "group:team-a"


def test_narrowest_audience_of_two_groups_is_empty() -> None:
    """两个不同组 ⇒ 空串（fail-closed）。"""
    assert narrowest_audience(["group:team-a", "group:team-b"]) == ""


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
    """不传 requester ⇒ 请求里没有身份。

    **判定在服务层**：装了准入层时，不带身份一律 fail-closed（拒绝）；
    没装准入层时，召回行为不变。请求模型本身只是「没有身份」。
    """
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


# ── 部分可见与 answer_redacted（ADR-0023）────────────────────────────────


def test_redacting_layer_marks_redact_tagged_items_as_partial() -> None:
    """带 ``acl_redact`` 的可见条目 ⇒ 部分可见（``answer_redacted``）。

    默认准入层只有可见/不可见两分，产生不了这一态；装饰器负责降级。
    """
    from thinkback.domain.admission import RedactingAdmissionLayer

    layer = RedactingAdmissionLayer(DefaultAdmissionLayer())
    result = layer.admit(
        requester=Requester(requester_id="alice"),
        candidates=[
            ("m1", {"acl_audience": "user:alice", "acl_redact": "true"}),
            ("m2", {"acl_audience": "user:alice"}),
        ],
    )

    assert result.admitted_ids == frozenset({"m1", "m2"})
    assert result.partial_ids == frozenset({"m1"})


def test_redacting_layer_does_not_change_visibility() -> None:
    """装饰器**不改变可见性**：不可见的条目仍然不可见。

    它只把「可见」降级为「部分可见」，不把「不可见」变成可见。
    """
    from thinkback.domain.admission import RedactingAdmissionLayer

    layer = RedactingAdmissionLayer(DefaultAdmissionLayer())
    result = layer.admit(
        requester=Requester(requester_id="alice"),
        candidates=[("m1", {"acl_audience": "user:bob", "acl_redact": "true"})],
    )

    assert result.admitted_ids == frozenset()
    assert result.partial_ids == frozenset()
    assert result.filtered_out == 1


def test_redacting_layer_ignores_a_false_redact_marker() -> None:
    """``acl_redact`` 按真值语义解析：``false`` / ``0`` 不算「需降级」。"""
    from thinkback.domain.admission import RedactingAdmissionLayer

    layer = RedactingAdmissionLayer(DefaultAdmissionLayer())
    result = layer.admit(
        requester=Requester(requester_id="alice"),
        candidates=[
            ("m1", {"acl_audience": "user:alice", "acl_redact": "false"}),
            ("m2", {"acl_audience": "user:alice", "acl_redact": "0"}),
            ("m3", {"acl_audience": "user:alice", "acl_redact": "yes"}),
        ],
    )

    assert result.partial_ids == frozenset({"m3"})


def test_partial_items_make_the_action_answer_redacted() -> None:
    """有部分可见条目 ⇒ 动作建议是 ``answer_redacted``（不是 ``answer``）。

    否则调用方会把明细原样说出去 —— 那正是这一态要防的。
    """
    context = AdmissionContext(
        requester=Requester(requester_id="alice"), layer=DefaultAdmissionLayer()
    )

    context.mark_partial("m1")

    assert context.partial_ids == frozenset({"m1"})
    assert context.suggested_action(has_items=True) is SuggestedAction.ANSWER_REDACTED


def test_partial_without_items_still_refuses() -> None:
    """没有可见内容时，部分可见标记**不**把 ``refuse`` 变成 ``answer_redacted``。

    有标记但没内容 = 什么都不能给 = 拒绝。
    """
    context = AdmissionContext(
        requester=Requester(requester_id="alice"), layer=DefaultAdmissionLayer()
    )
    context.count_filtered()
    context.mark_partial("m1")

    assert context.suggested_action(has_items=False) is SuggestedAction.REFUSE


# ── 标签落库形态 ─────────────────────────────────────────────────────────


def test_access_grant_audience_token_per_visibility() -> None:
    """三种可见性各自对应一个受众令牌。"""
    assert AccessGrant(visibility=Visibility.PRIVATE, owner_id="alice").audience() == "user:alice"
    assert AccessGrant(visibility=Visibility.GROUP, group_id="team-a").audience() == "group:team-a"
    assert AccessGrant(visibility=Visibility.PUBLIC).audience() == "public"


def test_access_grant_metadata_carries_the_redact_flag() -> None:
    """``redact=True`` ⇒ metadata 里带 ``acl_redact``（顶层标量）。

    不带它时写入方说「这条明细受限」这个信息就丢了，
    ``answer_redacted`` 也就无从触发。
    """
    metadata = AccessGrant(
        visibility=Visibility.PRIVATE, owner_id="alice", redact=True
    ).as_metadata()

    assert metadata[ACL_REDACT_KEY] == "true"


def test_access_grant_metadata_omits_the_redact_flag_by_default() -> None:
    """不标 redact ⇒ metadata 里**没有**这个键（不是写 ``false``）。

    写 ``false`` 会在向量库里多一个无用的过滤维度。
    """
    metadata = AccessGrant(visibility=Visibility.PRIVATE, owner_id="alice").as_metadata()

    assert ACL_REDACT_KEY not in metadata


# ── 引擎侧过滤条件的形状 ─────────────────────────────────────────────────


def test_empty_filter_has_no_groups() -> None:
    """空过滤 ⇒ 没有组（不是「一组无条件」）。"""
    from thinkback.domain.admission import AdmissionFilter

    assert AdmissionFilter().is_empty() is True
    assert AdmissionFilter().is_unrestricted() is False
    assert AdmissionFilter().groups_as_filters() == []


def test_unrestricted_filter_has_one_empty_group() -> None:
    """「无限制」是**一个空组**，与「没有条件」不是一回事。"""
    from thinkback.domain.admission import AdmissionFilter

    unrestricted = AdmissionFilter(groups=((),))

    assert unrestricted.is_empty() is False
    assert unrestricted.is_unrestricted() is True
    assert unrestricted.groups_as_filters() == [{}]


# ── fail-closed 结果的字段都要钉死（ADR-0022 §4）──────────────────────
#
# 「判定不可用 ⇒ 空集」只说对了一半：结果里的 ``reason`` / ``fail_closed``
# 是运维与审计看的东西，漏掉它们，一个「空集但标记成正常」的判定就看不出来。


def test_fail_closed_result_carries_the_reason_and_the_flag() -> None:
    """准入层抛异常 ⇒ 结果必须带 ``fail_closed=True`` 与原因（含异常类型名）。

    只断言「空集」是不够的：调用方无法区分「被挡住了」与「判定崩了」。
    """
    context = AdmissionContext(
        requester=Requester(requester_id="alice"),
        layer=FailingAdmissionLayer(ValueError("boom")),
    )

    result = context.admit([("m1", {})])

    assert result.admitted_ids == frozenset()
    assert result.fail_closed is True
    assert result.reason == "admission_unavailable:ValueError"
    assert result.filtered_out == 1
    assert context.fail_closed is True
    assert context.reason == "admission_unavailable:ValueError"


def test_fail_closed_through_admit_metadata_counts_and_blocks() -> None:
    """经 ``admit_metadata`` 的 fail-closed：挡住 **且** 计数。

    服务层的四条路径都走 ``admit_metadata`` —— 这里不计的话，
    动作建议会变成 ``no_memory``（「我没记住」）而不是 ``refuse``。
    """
    context = AdmissionContext(
        requester=Requester(requester_id="alice"),
        layer=FailingAdmissionLayer(),
    )

    assert context.admit_metadata({"acl_audience": "user:alice"}) is False
    assert context.filtered_out == 1
    assert context.suggested_action(has_items=False) is SuggestedAction.REFUSE


def test_fail_closed_result_reason_names_the_actual_exception_type() -> None:
    """原因里带的是**实际抛出的**异常类型名，不是个占位符。

    运行时要看的是「哪一类故障」——判定层超时与实现 bug 的处置不同。
    """
    context = AdmissionContext(
        requester=Requester(requester_id="alice"),
        layer=FailingAdmissionLayer(KeyError("k")),
    )

    result = context.admit([("m1", {})])

    assert result.reason.endswith(":KeyError")


# ── 命中计数要累加，不是覆盖或翻倍 ──────────────────────────────────────


def test_filtered_out_accumulates_across_entries() -> None:
    """两条被挡 ⇒ ``filtered_out == 2``（不是 1，也不是 2×N）。

    ``count_filtered`` 写成 `= 1` 或 `+= 2` 都会让这个数字失真 ——
    而它是调用方判断「有没有东西被挡住」的唯一依据（``refuse`` 还是
    ``no_memory`` 就靠它）。
    """
    context = AdmissionContext(
        requester=Requester(requester_id="alice"), layer=DefaultAdmissionLayer()
    )

    context.count_filtered()
    context.count_filtered()

    assert context.filtered_out == 2


def test_admit_metadata_counts_one_per_blocked_entry() -> None:
    """``admit_metadata`` 每挡住一条记一次（不多不少）。"""
    context = AdmissionContext(
        requester=Requester(requester_id="alice"), layer=DefaultAdmissionLayer()
    )

    assert context.admit_metadata({}) is False
    assert context.admit_metadata({}) is False
    assert context.filtered_out == 2


# ── 部分可见的累计与动作建议 ────────────────────────────────────────────


def test_partial_ids_accumulate_across_calls() -> None:
    """多次 ``admit`` 的部分可见条目要**并起来**，不是覆盖也不是求交。

    覆盖/求交都会把上一批的部分可见条目丢掉 —— 那样动作建议会退回
    ``answer``，明细就被原样说出去了。
    """
    from thinkback.domain.admission import RedactingAdmissionLayer

    layer = RedactingAdmissionLayer(DefaultAdmissionLayer())
    context = AdmissionContext(requester=Requester(requester_id="alice"), layer=layer)

    context.admit([("m1", {"acl_audience": "user:alice", "acl_redact": "true"})])
    context.admit([("m2", {"acl_audience": "user:alice", "acl_redact": "true"})])

    assert context.partial_ids == frozenset({"m1", "m2"})
    assert context.suggested_action(has_items=True) is SuggestedAction.ANSWER_REDACTED


def test_mark_partial_keeps_the_real_memory_id() -> None:
    """``mark_partial`` 记的是**真实 ID**，不是哨兵字符串。

    将来要按 ID 过滤掉不该给明细的那几条时，哨兵嵌不入。
    多次标记要**并起来**（第二次不能把第一条冲掉）。
    """
    context = AdmissionContext(
        requester=Requester(requester_id="alice"), layer=DefaultAdmissionLayer()
    )

    context.mark_partial("mem-a")
    context.mark_partial("mem-b")

    assert context.partial_ids == frozenset({"mem-a", "mem-b"})


def test_redact_marker_accepts_the_truthy_one() -> None:
    """``acl_redact="1"`` 也算需降级（真值语义的三种写法都要认）。"""
    from thinkback.domain.admission import RedactingAdmissionLayer

    layer = RedactingAdmissionLayer(DefaultAdmissionLayer())
    result = layer.admit(
        requester=Requester(requester_id="alice"),
        candidates=[("m1", {"acl_audience": "user:alice", "acl_redact": "1"})],
    )

    assert result.partial_ids == frozenset({"m1"})


def test_redacting_layer_passes_through_the_counters_and_flags() -> None:
    """装饰器要把 ``filtered_out`` / ``reason`` / ``fail_closed`` 原样传出去。

    传丢了，调用方就看不出「有东西被挡」（``refuse`` 退化成
    ``no_memory``）或「判定崩了」。
    """
    from thinkback.domain.admission import RedactingAdmissionLayer

    inner_result = AdmissionResult(
        admitted_ids=frozenset({"m1"}),
        filtered_out=3,
        reason="visibility_not_granted",
        fail_closed=False,
    )

    class _FixedLayer:
        def admit(self, *, requester, candidates):  # type: ignore[no-untyped-def]
            return inner_result

    layer = RedactingAdmissionLayer(_FixedLayer())  # type: ignore[arg-type]
    result = layer.admit(
        requester=Requester(requester_id="alice"),
        candidates=[("m1", {"acl_audience": "user:alice", "acl_redact": "true"})],
    )

    assert result.filtered_out == 3
    assert result.reason == "visibility_not_granted"
    assert result.fail_closed is False


# ── 默认准入层的 reason 语义 ────────────────────────────────────────────


def test_no_rejection_means_an_empty_reason() -> None:
    """一条都没被挡 ⇒ ``reason`` 是空串（不是常填的说明文字）。

    常填说明文字会让「放行了」与「挡住了」在审计日志里长得一样。
    """
    result = DefaultAdmissionLayer().admit(
        requester=Requester(requester_id="alice"),
        candidates=[("m1", {"acl_audience": "user:alice"})],
    )

    assert result.reason == ""


def test_rejection_carries_a_reason_without_any_content() -> None:
    """有被挡的 ⇒ reason 是固定标记（不含任何记忆内容）。"""
    result = DefaultAdmissionLayer().admit(
        requester=Requester(requester_id="alice"),
        candidates=[("m1", {"acl_audience": "user:bob"})],
    )

    assert result.reason == "visibility_not_granted"
    assert "bob" not in result.reason


# ── 默认参数与异常文案的精确值 ──────────────────────────────────────────


def test_audience_token_default_identifier_is_empty() -> None:
    """``audience_token`` 的默认 identifier 是空串（不是别的占位）。

    默认值写成别的值，``audience_token(AudienceKind.USER)`` 会产出
    ``user:XXXX`` 而不是 ``user:`` —— 那是个谁也对不上的令牌。
    """
    assert audience_token(AudienceKind.USER) == "user:"
    assert audience_token(AudienceKind.GROUP) == "group:"


def test_access_grant_rejects_a_blank_group_id_with_the_exact_message() -> None:
    """group 可见但组标识为空 ⇒ 报错（文案逐字钉死，运维要能搜到它）。"""
    with pytest.raises(ValueError) as excinfo:
        AccessGrant(visibility=Visibility.GROUP, group_id="  ")

    assert str(excinfo.value) == "group visibility requires a non-empty group_id"


def test_requester_rejects_an_empty_id_with_the_exact_message() -> None:
    """空 requester_id ⇒ 报错（文案逐字钉死）。"""
    with pytest.raises(ValueError) as excinfo:
        Requester(requester_id="")

    assert str(excinfo.value) == "requester_id must be non-empty"


def test_failing_layer_has_a_default_error_message() -> None:
    """``FailingAdmissionLayer()`` 不传异常时用固定文案（演练脚本要能认）。"""
    with pytest.raises(RuntimeError) as excinfo:
        FailingAdmissionLayer().admit(requester=Requester(requester_id="a"), candidates=[])

    assert str(excinfo.value) == "admission layer unavailable"


def test_redacting_layer_passes_through_fail_closed() -> None:
    """装饰器要把 ``fail_closed=True`` 传出去（不能因为默认 False 就丢了）。

    ``fail_closed`` 丢了，运维就看不出「判定崩了」——只会看到「全挡住了」。
    """

    class _FailingLayer:
        def admit(self, *, requester, candidates):  # type: ignore[no-untyped-def]
            return AdmissionResult(
                admitted_ids=frozenset({"m1"}),
                filtered_out=0,
                reason="admission_unavailable:RuntimeError",
                fail_closed=True,
            )

    from thinkback.domain.admission import RedactingAdmissionLayer

    layer = RedactingAdmissionLayer(_FailingLayer())  # type: ignore[arg-type]
    result = layer.admit(
        requester=Requester(requester_id="alice"),
        candidates=[("m1", {"acl_audience": "user:alice", "acl_redact": "true"})],
    )

    assert result.fail_closed is True
    assert result.reason == "admission_unavailable:RuntimeError"


# ── acl_redact 的真值解析（共用一个函数）───────────────────────────────


def test_is_redact_marked_accepts_the_three_truthy_spellings() -> None:
    """``1`` / ``true`` / ``yes`` 都算标记（大小写与空白不影响）。"""
    from thinkback.domain.admission import is_redact_marked

    for spelling in ("1", "true", "yes", "TRUE", "Yes", " true "):
        assert is_redact_marked({ACL_REDACT_KEY: spelling}) is True


def test_is_redact_marked_rejects_falsy_and_missing() -> None:
    """``0`` / ``false`` / ``no`` / 空串 / 没写这个键 ⇒ 未标记。"""
    from thinkback.domain.admission import is_redact_marked

    for spelling in ("0", "false", "no", ""):
        assert is_redact_marked({ACL_REDACT_KEY: spelling}) is False
    assert is_redact_marked({}) is False


def test_single_candidate_id_is_part_of_the_contract() -> None:
    """单条判定的占位 ID 是**契约**：自定义准入层据此认出「匿名单条判定」。

    改了这个值，自定义层就认不出来了（而且改动无声）。
    """
    from thinkback.domain.admission import SINGLE_CANDIDATE_ID

    seen: list[str] = []

    class _RecordingLayer:
        def admit(self, *, requester, candidates):  # type: ignore[no-untyped-def]
            seen.extend(str(memory_id) for memory_id, _ in candidates)
            return AdmissionResult(admitted_ids=frozenset(), filtered_out=len(candidates))

    context = AdmissionContext(requester=Requester(requester_id="alice"), layer=_RecordingLayer())  # type: ignore[arg-type]
    context.admit_metadata({"acl_audience": "user:alice"})

    assert seen == [SINGLE_CANDIDATE_ID]
    assert SINGLE_CANDIDATE_ID == "__single__"


# ── 空串受众（未打标）必须把交集压成空（ADR-0022 §4）────────────────────
#
# 审核复现的泄漏：``narrowest_audience(['public', ''])`` 原来返回
# ``'public'`` —— 空串被 filter 掉了，等于「未打标的那一轮不参与求交」。
# 未打标在其它地方都意味着「谁都看不到」，聚合时必须一致。


def test_narrowest_audience_of_a_labeled_and_an_unlabeled_round_is_empty() -> None:
    """有未打标轮次 ⇒ 交集为空（不是取那个有标签的）。

    这是审核复现的真实泄漏：public 轮 + 未打标轮合成摘要后，
    摘要的受众曾经是 ``public`` —— 未打标内容流给了所有人。
    """
    assert narrowest_audience(["public", ""]) == ""
    assert narrowest_audience(["user:alice", ""]) == ""
    assert narrowest_audience(["group:team-a", ""]) == ""
    assert narrowest_audience(["", "public"]) == ""


def test_narrowest_audience_with_any_unlabeled_round_is_empty() -> None:
    """只要有一轮未打标，不管其余轮是什么 ⇒ 空串。"""
    assert narrowest_audience(["public", "public", ""]) == ""
    assert narrowest_audience(["user:alice", "user:alice", ""]) == ""


# ── AccessGrant 从 dict / JSON 构造时的归一化 ──────────────────────────
#
# MCP 参数与 HTTP 请求体手解时，``visibility`` 是字符串而不是枚举。
# 不在构造时归一，``as_metadata()`` 的 ``.value`` 会在写入路径上抛
# AttributeError —— 实测 MCP append_memory 带 access_grant 就是这样炸的。


def test_access_grant_accepts_a_string_visibility() -> None:
    """``AccessGrant(visibility="private")`` 要能构造并产出正确受众。

    从 dict / JSON 构造是常态（MCP 参数、HTTP 手解请求体）。
    """
    grant = AccessGrant(visibility="private", owner_id="alice")

    assert grant.visibility is Visibility.PRIVATE
    assert grant.audience() == "user:alice"
    assert grant.as_metadata()[ACL_VISIBILITY_KEY] == "private"


def test_access_grant_normalizes_visibility_case_and_whitespace() -> None:
    """``" GROUP "`` 这样的写法也要归一（调用方从 YAML/表单传过来）。"""
    grant = AccessGrant(visibility=" GROUP ", group_id="team-a")

    assert grant.visibility is Visibility.GROUP
    assert grant.audience() == "group:team-a"


def test_access_grant_rejects_an_unknown_visibility() -> None:
    """非法 visibility 要报错，不能静默落成某个默认可见性。"""
    with pytest.raises(ValueError, match="visibility must be one of"):
        AccessGrant(visibility="secret")


def test_access_grant_accepts_a_string_redact_flag() -> None:
    """字符串布尔（``"true"`` / ``"1"``）也要认 —— JSON/YAML 里没有 bool。"""
    assert AccessGrant(visibility="public", redact="true").redact is True
    assert AccessGrant(visibility="public", redact="1").redact is True
    assert AccessGrant(visibility="public", redact="false").redact is False


# ── 只读探测（L3 的计数补录）────────────────────────────────────────────
#
# 背景：准入条件拼进引擎查询后（ADR-0022 §2），被挡条目根本不会返回给
# 服务层 —— 服务层「看不到」它们，也就不会逐条计数。于是存在且被拒的记忆
# 会被报成 ``no_memory``（「我没有」），而正确的答案是 ``refuse``。
#
# 补法是：用本地索引探测「本作用域内有多少条相关但被挡的记忆」，
# 再通过 ``add_filtered`` 一次性补上计数。这要求探测**只判定、不记账**
# （记账由调用方决定加在哪，否则同一批会被计两次）。


def test_is_admitted_metadata_is_a_read_only_probe() -> None:
    """纯判定：被挡时返回 False，但**不**改 ``filtered_out`` 也不改 ``partial_ids``。"""
    from thinkback.domain.admission import RedactingAdmissionLayer

    context = AdmissionContext(
        requester=Requester(requester_id="alice"),
        layer=RedactingAdmissionLayer(DefaultAdmissionLayer()),
    )

    # 别人的记忆 ⇒ 不可见，但不计数
    assert context.is_admitted_metadata({"acl_audience": "user:bob"}) is False
    assert context.filtered_out == 0
    # 自己且标了 redact 的记忆 ⇒ 可见，但不把 partial 记进上下文
    assert context.is_admitted_metadata({"acl_audience": "user:alice", "acl_redact": "true"})
    assert context.partial_ids == frozenset()
    assert context.filtered_out == 0


def test_is_admitted_metadata_fails_closed_when_the_layer_raises() -> None:
    """判定层抛异常 ⇒ probe 也必须说「不可见」，不能放行。"""
    context = AdmissionContext(
        requester=Requester(requester_id="alice"), layer=FailingAdmissionLayer()
    )

    assert context.is_admitted_metadata({"acl_audience": "public"}) is False
    # 纯判定不记 fail_closed —— 记账留给权威判定那条路
    assert context.fail_closed is False
    assert context.filtered_out == 0


def test_add_filtered_adds_the_whole_batch_once() -> None:
    """批量补计数：一次加 N（不是加 1，也不是乘 N）。"""
    context = AdmissionContext(
        requester=Requester(requester_id="alice"), layer=DefaultAdmissionLayer()
    )

    context.add_filtered(3)

    assert context.filtered_out == 3


def test_add_filtered_accumulates_over_existing_count() -> None:
    """补计数是**累加**，不是覆盖 —— 覆盖会把逐条计数抹掉。

    一次召回里可能既有「引擎带回来的被挡条目」（逐条 ``count_filtered``）
    又有「引擎没带回来的」（批量补），覆盖式记账会让前者凭空消失。
    """
    context = AdmissionContext(
        requester=Requester(requester_id="alice"), layer=DefaultAdmissionLayer()
    )

    context.count_filtered()
    context.add_filtered(2)

    assert context.filtered_out == 3


def test_add_filtered_never_subtracts_or_adds_zero() -> None:
    """0 与负数都是空操作 —— 负数会把计数**减掉**，把 ``refuse`` 抹成 ``no_memory``。"""
    context = AdmissionContext(
        requester=Requester(requester_id="alice"), layer=DefaultAdmissionLayer()
    )

    context.count_filtered()
    context.add_filtered(0)
    context.add_filtered(-2)

    assert context.filtered_out == 1


def test_add_filtered_turns_a_blocked_only_recall_into_refuse() -> None:
    """端到端效果：补上计数后动作建议从 ``no_memory`` 变成 ``refuse``。"""
    context = AdmissionContext(
        requester=Requester(requester_id="alice"), layer=DefaultAdmissionLayer()
    )

    assert context.suggested_action(has_items=False) is SuggestedAction.NO_MEMORY
    context.add_filtered(2)
    assert context.suggested_action(has_items=False) is SuggestedAction.REFUSE
