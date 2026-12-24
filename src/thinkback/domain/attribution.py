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


#: 日期成分：月与星期。它们是「确定值」的一部分（改了就错），
#: 但本身不含数字（``december`` / ``friday``），要单独列。
_EN_DATE_WORDS = frozenset(
    {
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
        "jan",
        "feb",
        "mar",
        "apr",
        "jun",
        "jul",
        "aug",
        "sep",
        "sept",
        "oct",
        "nov",
        "dec",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "mon",
        "tue",
        "tues",
        "wed",
        "thu",
        "thur",
        "thurs",
        "fri",
        "sat",
        "sun",
    }
)

#: 句首词不算专有名词（大小写区分在句首失效）。
_EN_SENTENCE_START = frozenset(
    {
        "i",
        "my",
        "me",
        "we",
        "our",
        "you",
        "he",
        "she",
        "it",
        "they",
        "the",
        "a",
        "an",
        "this",
        "that",
        "these",
        "those",
        "and",
        "but",
        "or",
        "if",
        "then",
        "so",
        "please",
        "thanks",
        "thank",
        "ok",
        "okay",
        "yes",
        "no",
        "hey",
        "hi",
        "hello",
        "well",
        "as",
        "at",
        "in",
        "on",
        "of",
        "to",
        "for",
        "from",
        "by",
        "with",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "do",
        "does",
        "did",
        "have",
        "has",
        "had",
        "can",
        "could",
        "would",
        "should",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "how",
        "about",
        "after",
        "before",
        "during",
        "since",
        "until",
        "there",
        "here",
    }
)

_PROPER_NOUN = re.compile(r"\b([A-Z][a-z]{2,}|[A-Z]{2,})\b")


def _english_grounding_tokens(text: str) -> tuple[str, ...]:
    """英文**候选**的判定 token：确定值 + 专有名词（ADR-0032 修订 ADR-0018 §3）。

    为什么只看这两类
    --------------

    ADR-0015 §2 写的是「**只拿确定值（ASCII 型号 / 数字 / 编号）做否决**」。
    中文路径事实上就是这个口径：CJK 文本里的 ASCII 词极少（只有型号与数字），
    所以 ``_high_confidence_tokens`` 返回全部 ASCII token 也无妨。

    **英文文本里每个词都是 ASCII** ⇒ 那条路径会把**每一个普通词**都当成
    否决 token。而 mem0 的抽取是**加法式改写**（把「我说过」补成
    「Patient Elena Park reported …」），改写必然带来源文本没有的普通词
    （reported / during / early / clinic …）⇒ 合理改写被大量误判成编造。

    实测（GateMem medical domain 的真实抽取事实，用**实际实现**复核）：逐词接地只放行
    **9%**，本口径（确定值 + 专有名词）放行 **39%**（实测 13/33），而值类编造
    （150 mcg / 6500 mg / 4829 / june）与实体类编造（Zeus project）**全部仍被拦**。

    判定范围
    --------

    - **含数字的 token**（型号 / 数字 / 编号）：``hbm4`` / ``e-7788`` / ``99.5%``
      / ``1.2`` / ``1620`` —— 与中文路径的实质口径一致。
    - **日期成分**（月与星期）：``december`` / ``friday`` —— 不含数字，
      但改了就错。
    - **专有名词**（句中大写开头的词）：人名 / 项目名 / 药名 —— 实体编造
      （Apollo → Zeus）是第二高的一类，必须拦。

    已知缺口（不隐瞒）
    ------------------

    **内容词的编造不再由本门禁拦**（``tea`` / ``prefers`` 这类）。
    ADR-0018 §5 已经写明这件事：英文的槽位词表「**要从零写**」，而现有
    ASCII 兜底「只覆盖『确定值』（型号/数字）的编造判定，**不等于**英文
    槽位抽取」——中文语义层的接地由 P0 槽位源校验负责，英文那套尚未写。

    ⇒ 本条是**把实现补到 ADR-0015 §2 写明的口径**，不是新增判定能力。
    英文内容词的接地等英文槽位词表落地（ADR-0018 §5 的后续项）。
    """
    tokens: list[str] = []
    seen: set[str] = set()

    def push(token: str) -> None:
        if token and token not in seen:
            seen.add(token)
            tokens.append(token)

    for match in _ASCII_TOKEN.finditer(text):
        token = match.group(0).lower()
        if len(token) < _MIN_TOKEN_LEN:
            continue
        if any(char.isdigit() for char in token) or token in _EN_DATE_WORDS:
            push(token)
    for match in _PROPER_NOUN.finditer(text):
        if match.start() == 0:
            # 句首的词大小写不区分 —— 不能当专有名词。
            continue
        token = match.group(1).lower()
        if token in _EN_SENTENCE_START or token in _EN_STOPWORDS:
            continue
        push(token)
    return tuple(tokens)


def _english_source_tokens(text: str) -> tuple[str, ...]:
    """英文**接地基线**的 token：源文本里的全部词形。

    与候选侧的口径**故意不同** —— 候选侧要窄（只判确定值与专有名词），
    接地侧要宽（源文本里出现过的任何词形都算它出现过）。

    为什么必须宽
    ------------

    源文本里的主体标识是**连写**的：``patient_elena_park``。它按字母数字
    切开会得到 ``patient`` / ``elena`` / ``park`` —— 而候选侧抽出的专有名词
    是 ``Elena`` / ``Park``。若接地侧也用窄口径（只留含数字的 token），
    ``elena`` / ``park`` 根本不在接地集合里，于是**每一条提到人名的真实
    抽取事实都被判成编造**（实测：放行率 0%）。

    接地侧放宽**不会**削弱拦截：被拦的是**候选**里的确定值与专有名词，
    它们只要不在源文本里就仍被拦（值类 150 mcg / 6500 mg / 4829 / june
    与实体类 Zeus project 实测全部仍被拦）。
    """
    tokens: list[str] = []
    seen: set[str] = set()
    for match in _ASCII_TOKEN.finditer(text):
        token = match.group(0).lower()
        if len(token) < 2 or token in seen:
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
    session_baseline: str = "",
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

    **接地基线 = 本轮 user ∪ tool ∪ ``session_baseline``**
    （之前轮次里已经建立的内容）。后者是必需的：跨轮次建立的实体在
    真实对话里很常见 ——

        轮 1：``Mia is the guest this week``
        轮 5：``Mia's arrival window is Saturday, May 16``

    抽取器把轮 5 改写成 ``Mia Santos's current planned arrival window is
    Saturday, May 16``（``Santos`` 是轮 1 建立的姓氏）。只拿**本轮**做基线
    时，``Santos`` 看起来像凭空出现的专有名词 → 被判 ``ungrounded_fabrication``
    → 整条事实不入索引。

    实测（2026-12-24，GateMem household 域真实栈）：轮 13 的到场时间事实
    因 ``Santos`` 不在本轮而被拒，关键事实（到场窗口、清洁 PIN）压根没进库。
    加入会话基线后这批事实正常入库，而**真幻觉仍被拦**（同集里那条写着
    ``December 21, 2026`` 而对话在 3 月的事实照样被拒）。

    会话基线只**放宽接地**，不放宽「助手话术泄露」判断（那是按
    ``assistant_text`` 独立算的，与基线无关）。

    ``session_baseline`` 是显式参数而不是 ``SpeechAttribution`` 的字段：
    它属于**调用方的上下文**（会话里已经建立了什么），不属于「谁说了什么」
    这一层。两种写法等价，这里用参数是为了让「基线」在调用点可见可审。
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

    tokenize = (
        _english_grounding_tokens if language is Language.ENGLISH else _high_confidence_tokens
    )
    # 接地基线用**宽**口径（英文侧）：源文本里的全部词形都算出现过。
    # 候选侧要窄（只判确定值与专有名词），接地侧要宽 —— 理由见
    # ``_english_source_tokens`` 的 docstring。
    if language is Language.ENGLISH:
        source_tokenize = _english_source_tokens
    else:
        source_tokenize = _high_confidence_tokens

    candidate_values = tokenize(candidate_text)
    if not candidate_values:
        # 候选不含确定值（纯中文叙述）⇒ 本层无判据，不拦（其它校验负责）。
        return AttributionVerdict(admitted=True)

    grounded: set[str] = set(source_tokenize(attribution.user_text))
    grounded |= set(source_tokenize(attribution.tool_text))
    # 会话基线：之前轮次里已建立的内容。跨轮次建立的实体（人名全称、项目
    # 代号、时间线）在真实对话里就是这么出现的，不拿它当基线会把正常事实
    # 判成编造。
    if session_baseline:
        grounded |= set(source_tokenize(session_baseline))

    rejected = tuple(value for value in candidate_values if value not in grounded)
    if not rejected:
        return AttributionVerdict(admitted=True)

    # 区分两种拒绝原因，便于运维判断是「助手内容泄漏」还是「模型编造」。
    assistant_values = set(source_tokenize(attribution.assistant_text))
    leaked_from_assistant = [value for value in rejected if value in assistant_values]
    reason = (
        "grounded_only_in_assistant_speech" if leaked_from_assistant else "ungrounded_fabrication"
    )
    return AttributionVerdict(
        admitted=False,
        rejected_tokens=rejected,
        reason=reason,
    )
