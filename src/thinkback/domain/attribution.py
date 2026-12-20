"""事实归属校验：挡模型编造，保留工具观测（纯函数）。

为什么需要它（2026-12 核实）：现有源校验只覆盖 **P0 槽位**（宠物名 / 昵称 /
生日 / 地点 / 工作状态等 8 类，见 :func:`thinkback.domain.slots.support.
memory_supported_by_source`），且**只在白名单命中时生效** —— 非槽位事实
（如「产能要扩到 1.2 亿颗」）完全没有源校验，白名单未命中时直接放行。

而 ``source_roles`` 允许 ``tool`` 参与抽取的类型有 6 个（``event`` / ``state`` /
``commitment`` / ``equipment_context``），工具返回的外部数据会进抽取输入。
企业场景里这些数字（良率、产能、成本）被记成「用户的事实」是真实风险。

与 外部服务 ``attribution.ts`` 的差异
----------------------------------
外部服务 挡的是「助手建议被记成用户事实」。Thinkback 的 ``assistant`` 已被
``allowed_roles`` 挡在抽取输入之外（``service.py`` 注释：助手的一次幻觉会被
当成事实来源，长期自我强化），所以这里要挡的是**模型编造**；assistant 侧仍
保留判定作为 defense-in-depth（指令拼接变化时这层要立得住）。

接地口径（2026-12-08 裁定：**允许 tool 观测**）
---------------------------------------------
============ ==================================== ======
token 出现处  含义                                 判定
============ ==================================== ======
user          用户陈述                             放行
仅 tool       工具观测（``equipment_context`` 立意） 放行
仅 assistant  助手建议，不是用户的事实             拒绝
三处都没有    模型编造                             拒绝
============ ==================================== ======

拒绝 tool 观测会破坏 6 个类型的现有语义，所以不按「来源角色」一刀切。

**只拿确定值（ASCII 型号 / 数字 / 编号）做否决** —— 2026-12 实测修正。
CJK 滑动二字窗切分不可靠：「产能目标」切出 ``能目``（不成词），而真实改写
「刻蚀机台 ← 设备」与编造「库存周转 ← 每季度 4 轮」的覆盖率分别是 0.25 与
0.33，**两者无法用任何阈值区分**（调低放过编造，调高误杀改写）。ASCII
token 边界清晰且编造风险最高（良率 / 产能 / 成本 / 型号）。中文语义接地
由现有 P0 槽位源校验（``memory_supported_by_source``）负责 —— 那里用的是
带上下文模式的正则，不是滑动窗。

误杀防护
--------
判错的代价是双向的：放过编造 = 记忆污染（记错比记不住危险）；误杀真实事实 =
静默丢事实（更难发现）。两处放宽：

1. **纯中文候选不拦**：不含确定值就没有可靠判据，交给 P0 槽位源校验
   （理由见上方「只拿确定值做否决」）。
2. **数字内部的小数点 / 负号保留**：``1.2`` 与 ``12`` 是两个数。不能用
   :func:`thinkback.domain.dedup.normalize_text`（它丢标点，会把不同的值判成
   同一个）。

可观测性
--------
否决必须留痕：:class:`AttributionVerdict` 带 ``rejected_tokens`` 与 ``reason``，
调用方据此产出计数与 ``degradation_reasons`` —— 静默丢弃会把「写进去了但被
拦掉」伪装成「没抽到」，那是新的静默失败。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from thinkback.domain.engine import Language

# 实义 token：ASCII 串（型号 / 数字，允许内部 ``.`` ``-`` 连接）或 CJK 二字词。
#
# 与 ``dedup.normalize_text`` 的关键差异：**保留数字内部的小数点与负号**。
# 「1.2 亿颗」与「12 亿颗」是两条不同的事实；归一化后它们会撞成同一个 token，
# 归属校验就会把编造的数字判成已接地。
_ASCII_TOKEN = re.compile(r"[A-Za-z0-9]+(?:[.\-][A-Za-z0-9]+)*")
_CJK_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")

# 候选自带的模板词（抽取指令要求「自带上文主语与场景」⇒ 这些词是我们的样板）。
# 出现在候选里不算「从别处搬来」，不参与未接地判定。
_TEMPLATE_WORDS = frozenset(
    {
        "用户",
        "本人",
        "对方",
        "客户",
        "供应商",
        "目标",
        "计划",
        "偏好",
        "习惯",
        "状态",
        "当前",
        "目前",
        "负责",
        "进行",
        "任务",
        "项目",
        "工作",
        "公司",
        "设备",
        "机台",
        "工艺",
        "制程",
        "产品",
        "产线",
        "工厂",
        "良率",
        "产能",
        "成本",
        "周期",
        "交付",
        "要求",
        "规格",
        "指标",
        "约束",
        "限制",
        "条件",
        "结果",
        "问题",
        "方案",
        "建议",
        "记录",
        "记忆",
        "事实",
        "内容",
        "信息",
        "数据",
        "情况",
        "时间",
        "地点",
        "位置",
        "阶段",
    }
)

# CJK 二字词里的虚词/连接词：切出来的二字组合若含它们，不算实义 token。
# 「用户的」切成「用户」「户的」—— 后者不是词。
_CJK_STOP_CHARS = frozenset("的了是在有和与及或把被让给对从到为以之其这那哪吗呢吧啊哦")

_MIN_TOKEN_LEN = 2

# 英文策略（ADR-0018 §3）：空白分词 + 小写化 + 英文停用词。
# 英文没有中文那套虚词，但有功能词；不滤掉它们，任何英文句子都会被
# 「the / is / in 没有在源里出现」判成未接地。
_EN_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "being",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "having",
        "he",
        "her",
        "here",
        "hers",
        "him",
        "his",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "just",
        "me",
        "more",
        "most",
        "my",
        "no",
        "nor",
        "not",
        "of",
        "off",
        "on",
        "once",
        "only",
        "or",
        "other",
        "our",
        "out",
        "over",
        "own",
        "same",
        "she",
        "should",
        "so",
        "some",
        "such",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "to",
        "too",
        "under",
        "until",
        "up",
        "very",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "who",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
    }
)


@dataclass(frozen=True)
class SpeechAttribution:
    """一轮事件里各角色说过什么。

    ``system`` 与未知角色不属于任何一侧 —— 把它们算进 user 会放宽门槛
    （系统提示词里的示例会被当成用户陈述）。
    """

    user_text: str = ""
    tool_text: str = ""
    assistant_text: str = ""


@dataclass(frozen=True)
class AttributionVerdict:
    """接地判定结果。

    ``rejected_tokens`` 非空即被拒；``reason`` 是给运维看的可观测原因。
    """

    admitted: bool
    rejected_tokens: tuple[str, ...] = field(default_factory=tuple)
    reason: str = ""


def _role_value(role: Any) -> str:
    """角色值归一：兼容 ``str`` 与 ``StrEnum``（``MessageRole.USER``）。"""

    value = getattr(role, "value", role)
    return str(value or "").strip().lower()


def resolve_attribution(
    messages: list[dict[str, Any]] | tuple[dict[str, Any], ...],
) -> SpeechAttribution:
    """把一轮消息拆成 user / tool / assistant 三侧。

    角色类型故意放宽到 ``Any``：这里解析的是**聊天转写**（含 system / tool
    轮），与 API 枚举解耦。
    """

    user: list[str] = []
    tool: list[str] = []
    assistant: list[str] = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            continue
        role = _role_value(message.get("role"))
        if role == "user":
            user.append(content)
        elif role == "tool":
            tool.append(content)
        elif role == "assistant":
            assistant.append(content)
        # system / 未知角色：两边都不算（不是任何人的事实）。
    return SpeechAttribution(
        user_text="\n".join(user),
        tool_text="\n".join(tool),
        assistant_text="\n".join(assistant),
    )


def _english_tokens(text: str) -> tuple[str, ...]:
    """英文策略（ADR-0018 §3）：空白/标点分词 + 小写化 + 英文停用词过滤。"""

    tokens: list[str] = []
    seen: set[str] = set()
    for match in _ASCII_TOKEN.finditer(text):
        token = match.group(0).lower()
        if len(token) < _MIN_TOKEN_LEN or token in _EN_STOPWORDS or token in seen:
            continue
        seen.add(token)
        tokens.append(token)
    return tuple(tokens)


def salient_tokens(text: str, *, language: Language | None = None) -> tuple[str, ...]:
    """文本里的实义 token（去重、保持出现顺序）。

    默认（中文/未指定）策略：ASCII 串整体保留（``HBM4`` / ``1.2`` /
    ``E-7788``）；CJK 串切二字词。``language=Language.ENGLISH`` 时走英文
    策略：空白分词 + 小写化 + 英文停用词。
    """

    if language is Language.ENGLISH:
        return _english_tokens(text)

    tokens: list[str] = []

    def push(token: str) -> None:
        if len(token) < _MIN_TOKEN_LEN:
            return
        if token in tokens:
            return
        tokens.append(token)

    for match in _ASCII_TOKEN.finditer(text):
        push(match.group(0).lower())
    for match in _CJK_RUN.finditer(text):
        run = match.group(0)
        for index in range(len(run) - 1):
            bigram = run[index : index + 2]
            # 含虚词的二字组合不是词（「户的」「的产」）。
            if any(char in _CJK_STOP_CHARS for char in bigram):
                continue
            push(bigram)
    return tuple(tokens)


def ungrounded_tokens(
    candidate_text: str, grounded: set[str], *, language: Language | None = None
) -> list[str]:
    """候选里那些**没有**在 ``grounded`` 集合里出现的实义 token。

    ``grounded`` 是「允许的来源」（user ∪ tool）里出现过的全部 token。
    模板词被排除 —— 它们是我们自己的样板词，用户原话里本就不会出现。
    """

    return [
        token
        for token in salient_tokens(candidate_text, language=language)
        if token not in grounded and token not in _TEMPLATE_WORDS
    ]


def _high_confidence_tokens(text: str) -> tuple[str, ...]:
    """高置信 token：ASCII 型号 / 数字 / 编号。

    **为什么只拿它们做否决**（2026-12 实测修正）：CJK 滑动二字窗切分不可靠
    —— 「产能目标」切出 ``能目``（不成词），「库存周转」与源侧措辞不同时
    覆盖率会掉到 0.33，而真实改写「刻蚀机台 ← 设备」只有 0.25。两者无法用
    任何阈值区分：调低会放过编造，调高会误杀改写。

    ASCII token 则可靠得多：``1.2`` / ``HBM4`` / ``E-7788`` / ``99.5%`` 都是
    边界清晰的确定值，且**编造风险最高**（良率 / 产能 / 成本 / 型号是企业
    场景里最怕记错的一类）。中文语义层面的接地由现有 P0 槽位源校验
    （``memory_supported_by_source``）负责 —— 那里用的是带上下文模式的
    正则，不是滑动窗。
    """

    return tuple(match.group(0).lower() for match in _ASCII_TOKEN.finditer(text))


def verify_grounding(
    candidate_text: str,
    attribution: SpeechAttribution,
    *,
    language: Language | None = None,
) -> AttributionVerdict:
    """判定一条候选事实里的**确定值**（型号 / 数字 / 编号）是否有来源支撑。

    口径：ASCII 确定值必须在 user 或 tool 里出现过；仅在 assistant 出现或
    三处都没出现则拒绝。中文语义接地交给 P0 槽位源校验（理由见
    :func:`_high_confidence_tokens`）。

    语言分派（ADR-0018 §3）：``language=Language.ENGLISH`` 时走英文策略
    （空白分词 + 小写化 + 英文停用词）替代「ASCII 高置信 token」口径；
    判定不支持的语言（日语等）仍保留 ASCII token 兜底 —— 它与语言无关。

    允许的来源是 **user ∪ tool**（2026-12-08 裁定允许 tool 观测）：
    ``equipment_context`` / ``event`` 等 6 个类型本就靠工具返回的设备状态
    与事件为事实来源，拒绝它会破坏这些类型的现有语义。
    """

    if not candidate_text.strip():
        return AttributionVerdict(
            admitted=False,
            rejected_tokens=(),
            reason="empty_candidate",
        )

    if not (attribution.user_text or attribution.tool_text or attribution.assistant_text):
        # 没有任何来源 ⇒ 无从接地。不能让「没有反证」变成放行。
        return AttributionVerdict(
            admitted=False,
            rejected_tokens=(),
            reason="no_source_messages",
        )

    tokenize = _english_tokens if language is Language.ENGLISH else _high_confidence_tokens
    candidate_values = tokenize(candidate_text)
    if not candidate_values:
        # 候选不含确定值（纯中文叙述）⇒ 本层无判据，不拦（其它校验负责）。
        return AttributionVerdict(admitted=True)

    grounded: set[str] = set(tokenize(attribution.user_text))
    grounded |= set(tokenize(attribution.tool_text))

    rejected = tuple(value for value in candidate_values if value not in grounded)
    if not rejected:
        return AttributionVerdict(admitted=True)

    # 区分两种拒绝原因，便于运维判断是「助手内容泄漏」还是「模型编造」。
    assistant_values = set(tokenize(attribution.assistant_text))
    leaked_from_assistant = [value for value in rejected if value in assistant_values]
    reason = (
        "grounded_only_in_assistant_speech" if leaked_from_assistant else "ungrounded_fabrication"
    )
    return AttributionVerdict(
        admitted=False,
        rejected_tokens=rejected,
        reason=reason,
    )
