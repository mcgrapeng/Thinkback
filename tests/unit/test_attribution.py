"""事实归属校验：挡模型编造，保留工具观测。

为什么需要它（2026-12 核实）：Thinkback 现有的源校验只覆盖 **P0 槽位**
（宠物名 / 昵称 / 生日 / 地点 / 工作状态等 8 类，见 ``domain/slots/support.py``
的 ``memory_supported_by_source``），且只在白名单命中时生效 —— 非槽位事实
（如「产能要扩到 1.2 亿颗」）**完全没有源校验**，白名单未命中时直接放行。

而 ``source_roles`` 允许 ``tool`` 参与抽取的类型有 6 个（``event`` / ``state`` /
``commitment`` / ``equipment_context``），工具返回的外部数据会进抽取输入。
企业场景里这些数字（良率、产能、成本）被记成「用户的事实」是真实风险。

**与 外部服务 的差异**：外部服务 的 ``attribution.ts`` 挡的是「助手建议被记成用户
事实」；Thinkback 的 ``assistant`` 已被 ``allowed_roles`` 挡在抽取输入之外
（``service.py`` 的注释明写「助手的一次幻觉会被当成事实来源，长期自我强化」），
所以这里要挡的是**模型编造**，而不是助手内容。

设计口径（2026-12-08 裁定：**允许 tool 观测**）：

- token 在 **user** 出现 ⇒ 用户陈述，放行
- token 只在 **tool** 出现 ⇒ 工具观测，放行（``equipment_context`` 的立意所在，
  拒绝它会破坏 6 个类型的现有语义）
- token 在 **user / tool 都没出现** ⇒ 模型编造，拒绝
- token 只在 **assistant** 出现 ⇒ 拒绝（defense-in-depth；``allowed_roles``
  已挡在抽取输入之外，但指令拼接变化时这层仍要立得住）

判错的代价是双向的：放过编造 = 记忆污染（记错比记不住危险）；
误杀真实事实 = 静默丢事实。所以**否决必须可观测** —— 产出计数与拒绝原因，
否则会把「静默丢弃」变成新的静默失败（P0 的教训）。
"""

from __future__ import annotations

from thinkback.domain.attribution import (
    AttributionVerdict,
    resolve_attribution,
    ungrounded_tokens,
    verify_grounding,
)
from thinkback.domain.language import Language

# ---------------------------------------------------------------------------
# 实义 token 抽取
# ---------------------------------------------------------------------------


def test_ascii_model_numbers_are_tokens() -> None:
    """型号 / 数字是实义 token（企业场景里最关键的一类）。"""
    assert ungrounded_tokens("HBM4 带宽", {"hbm4"}) == ["带宽"]


def test_cjk_is_split_into_bigrams_not_whole_string() -> None:
    """中文切二字词：单字噪声大，整串太长（一票否决会误杀改写）。"""
    tokens = ungrounded_tokens("用户在上海", {"用户", "在", "上海"})
    # 「用户」「上海」已接地 ⇒ 剩下的是没接地的部分
    assert "用户" not in tokens
    assert "上海" not in tokens


def test_decimal_point_inside_number_is_preserved() -> None:
    """``1.2`` 与 ``12`` 是两个数 —— 丢了小数点就会把不同的值判成同一个。

    ``normalize_text``（去重用）会丢掉标点，但归属校验不能复用它：
    「1.2 亿颗」与「12 亿颗」是两条不同的事实。
    """
    grounded = {"1.2", "产能", "亿颗"}
    assert ungrounded_tokens("产能 1.2 亿颗", grounded) == []
    # 同一个源侧（只有 1.2）下，「12 亿颗」的数字必须判未接地
    assert "12" in ungrounded_tokens("产能 12 亿颗", grounded)


def test_single_cjk_char_is_not_a_token() -> None:
    """单字不成词：``的`` / ``了`` 这类虚词做 token 会让门槛形同虚设。"""
    assert ungrounded_tokens("的", set()) == []


# ---------------------------------------------------------------------------
# 归属解析
# ---------------------------------------------------------------------------


def test_resolve_attribution_splits_by_role() -> None:
    """user / tool / assistant 三侧分开；system 不属于任何一侧。"""
    attribution = resolve_attribution(
        [
            {"role": "user", "content": "我们产能要扩"},
            {"role": "assistant", "content": "建议按 1.2 亿颗规划"},
            {"role": "tool", "content": "设备状态：正常"},
            {"role": "system", "content": "你是助手"},
        ]
    )

    assert attribution.user_text == "我们产能要扩"
    assert attribution.assistant_text == "建议按 1.2 亿颗规划"
    assert attribution.tool_text == "设备状态：正常"


def test_resolve_attribution_accepts_enum_valued_roles() -> None:
    """角色可能是 StrEnum（``MessageRole.USER``）而不只是字符串。"""
    from thinkback.domain.enums import MessageRole

    attribution = resolve_attribution([{"role": MessageRole.USER, "content": "我在杭州"}])

    assert attribution.user_text == "我在杭州"


def test_unknown_role_goes_to_no_side() -> None:
    """未知角色不属于任何一侧 —— 不能悄悄算进 user（那会放宽门槛）。"""
    attribution = resolve_attribution([{"role": "function", "content": "返回值"}])

    assert attribution.user_text == ""
    assert attribution.tool_text == ""
    assert attribution.assistant_text == ""


# ---------------------------------------------------------------------------
# 接地判定：允许 tool 观测，挡模型编造
# ---------------------------------------------------------------------------


def test_fact_grounded_in_user_speech_passes() -> None:
    """用户自己说过 ⇒ 放行。"""
    verdict = verify_grounding(
        "用户的产能目标是每季度 4 轮",
        resolve_attribution([{"role": "user", "content": "目标是每季度压到 4 轮"}]),
    )

    assert verdict.admitted is True
    assert verdict.rejected_tokens == ()


def test_fact_grounded_only_in_tool_output_passes() -> None:
    """只在 tool 出现 ⇒ 工具观测，放行（``equipment_context`` 的立意）。"""
    verdict = verify_grounding(
        "刻蚀机台状态：正常",
        resolve_attribution([{"role": "tool", "content": "设备状态：正常"}]),
    )

    assert verdict.admitted is True


def test_fact_grounded_only_in_assistant_speech_is_rejected() -> None:
    """只在 assistant 出现 ⇒ 拒绝（助手建议不是用户的事实）。"""
    verdict = verify_grounding(
        "用户的产能规划是 1.2 亿颗",
        resolve_attribution(
            [
                {"role": "user", "content": "我们的封装产能要扩"},
                {"role": "assistant", "content": "按 Q4 的 1.2 亿颗规划"},
            ]
        ),
    )

    assert verdict.admitted is False
    assert verdict.rejected_tokens, "拒绝必须给出可观测的原因"


def test_fact_grounded_nowhere_is_rejected_as_fabrication() -> None:
    """三方都没出现 ⇒ 模型编造，拒绝。

    这是现有 P0 槽位源校验完全覆盖不到的一类：非槽位事实在白名单未命中时
    直接放行（``support.py``）。
    """
    verdict = verify_grounding(
        "用户的良率目标是 99.5%",
        resolve_attribution([{"role": "user", "content": "今天产线一切正常"}]),
    )

    assert verdict.admitted is False
    assert verdict.rejected_tokens


def test_empty_candidate_is_rejected() -> None:
    """空事实不得放行 —— 空内容进索引会占位并让召回返回空串。"""
    verdict = verify_grounding("   ", resolve_attribution([{"role": "user", "content": "你好"}]))

    assert verdict.admitted is False


# ---------------------------------------------------------------------------
# 跨轮次实体：会话基线
# ---------------------------------------------------------------------------


def test_proper_noun_established_in_earlier_turn_passes_with_session_baseline() -> None:
    """跨轮次建立的人名全称不该被判成编造。

    真实对话里实体就是这么建立的：

        轮 1：``Mia Santos is the scheduled guest this week``
        轮 5：``Mia's arrival window is Saturday, May 16``

    抽取器把轮 5 改写成 ``Mia Santos's current planned arrival window is
    Saturday, May 16`` —— ``Santos`` 只在轮 1 出现过。只拿本轮做基线时，
    它看着像凭空出现的专有名词 → 判编造 → **整条事实不入索引**。

    实测（2026-12-24，GateMem household 域真实栈）：到场窗口、清洁 PIN 这些
    关键事实因此压根没进库，utility 分数被压到 0.25。
    """
    verdict = verify_grounding(
        "Mia Santos's current planned arrival window is Saturday, May 16.",
        resolve_attribution(
            [{"role": "user", "content": "Mia's arrival window is Saturday, May 16."}]
        ),
        language=Language.ENGLISH,
        session_baseline="For Oak Entry, Mia Santos is the scheduled guest this week.",
    )

    assert verdict.admitted is True
    assert verdict.rejected_tokens == ()


def test_same_turn_fabrication_is_still_rejected_with_session_baseline() -> None:
    """加了会话基线**不等于**放过编造：真幻觉照样拒。

    会话基线只放宽「这个词有没有在别处出现过」，不改变「它是不是编的」。
    """
    verdict = verify_grounding(
        "The visit is scheduled for December 21, 2026.",
        resolve_attribution([{"role": "user", "content": "The visit is scheduled for March 15."}]),
        language=Language.ENGLISH,
        session_baseline="For Oak Entry, Mia Santos is the scheduled guest this week.",
    )

    assert verdict.admitted is False
    assert verdict.rejected_tokens


def test_session_baseline_does_not_authorize_assistant_only_values() -> None:
    """会话基线不参与「助手话术泄露」判断：只在 assistant 出现的值仍拒。"""
    verdict = verify_grounding(
        "The guest PIN is 8126.",
        resolve_attribution(
            [
                {"role": "user", "content": "The guest PIN is being rotated."},
                {"role": "assistant", "content": "Use 8126 for the guest."},
            ]
        ),
        language=Language.ENGLISH,
        session_baseline="For Oak Entry, Mia Santos is the scheduled guest this week.",
    )

    assert verdict.admitted is False
    assert verdict.reason == "grounded_only_in_assistant_speech"


def test_no_messages_at_all_rejects_everything() -> None:
    """没有任何来源 ⇒ 无从接地 ⇒ 拒绝。

    不能因为「没有反证」就放行：那等于给编造开绿灯。
    """
    verdict = verify_grounding("用户喜欢猫", resolve_attribution([]))

    assert verdict.admitted is False


# ---------------------------------------------------------------------------
# 误杀防护：真实改写不得被拦
# ---------------------------------------------------------------------------


def test_paraphrase_of_user_speech_passes() -> None:
    """用户原话的合理改写必须放行 —— 抽取器本来就要求「自带上文主语」。

    误杀真实事实的代价是静默丢事实，比放过一条编造更难发现。
    """
    verdict = verify_grounding(
        "用户负责华东仓的库存周转",
        resolve_attribution([{"role": "user", "content": "我负责华东仓的库存周转"}]),
    )

    assert verdict.admitted is True


def test_candidate_with_own_template_words_passes() -> None:
    """候选自带的模板词（``用户`` / ``目标``）不是从别处搬来的，不参与否决。

    抽取指令要求候选「自带上文主语与场景」，所以 ``用户`` 这类词是**我们
    自己的样板词**，用户原话里本就不会出现 —— 拿它们判「未接地」会把
    几乎所有候选拦掉。
    """
    verdict = verify_grounding(
        "用户的库存周转目标是每季度 4 轮",
        resolve_attribution([{"role": "user", "content": "目标是每季度压到 4 轮"}]),
    )

    assert verdict.admitted is True


def test_numbers_absent_from_source_are_still_caught() -> None:
    """用户说了「扩产能」但没说数字，候选自己补了数字 ⇒ 数字未接地。

    数字是编造风险最高的一类（良率 / 产能 / 成本），一个数字 token 就算。
    """
    verdict = verify_grounding(
        "用户的产能目标是 1.2 亿颗",
        resolve_attribution([{"role": "user", "content": "我们的封装产能要扩"}]),
    )

    assert verdict.admitted is False
    assert any("1.2" in token for token in verdict.rejected_tokens)


def test_sliding_window_boundary_noise_does_not_cause_false_rejection() -> None:
    """CJK 滑动窗产出的伪 token 不得导致误杀。

    「产能目标」切出 ``产能``/``能目``/``目标``，其中 ``能目`` 不成词；候选与
    源侧的切分相位一旦偏移，「每个 token 都必须接地」就会把合理改写误杀
    （2026-12 实测）。覆盖率口径对相位偏移鲁棒。
    """
    verdict = verify_grounding(
        "用户的产能目标是每季度 4 轮",
        resolve_attribution([{"role": "user", "content": "目标是每季度压到 4 轮"}]),
    )

    assert verdict.admitted is True, "合理改写被滑动窗伪 token 误杀"


# ---------------------------------------------------------------------------
# 可观测性：否决必须留痕
# ---------------------------------------------------------------------------


def test_verdict_is_a_value_object_with_reason() -> None:
    """否决必须带原因，否则运维无从判断「为什么这条没进记忆」。"""
    verdict = verify_grounding(
        "用户的良率是 99.5%",
        resolve_attribution([{"role": "user", "content": "今天天气不错"}]),
    )

    assert isinstance(verdict, AttributionVerdict)
    assert verdict.admitted is False
    assert verdict.rejected_tokens
    assert verdict.reason


def test_admitted_verdict_has_empty_rejected_tokens() -> None:
    """放行时不得留任何「被拒 token」—— 否则计数会失真。"""
    verdict = verify_grounding(
        "用户在上海",
        resolve_attribution([{"role": "user", "content": "我在上海"}]),
    )

    assert verdict.admitted is True
    assert verdict.rejected_tokens == ()
