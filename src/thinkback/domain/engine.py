"""引擎中立的 L3 记忆引擎端口（ADR-0016）。

这个模块定义 Thinkback 与「记忆引擎」之间的契约。引擎负责事实抽取与
语义检索，不负责写入的完成语义、删除与保留、身份与策略、上下文装配
（``CONTEXT.md`` 的边界）。

为什么需要它：``domain/ports.py`` 的 ``MemoryBackend`` 是 mem0 形状的 ——
``add`` 返回 ``{"id","memory","event"}`` 字典、``search`` 的 ``explain``
拿的是 mem0 的三路分数分解、``purge_history`` 直接操作 mem0 的 SQLite
内部表。换引擎不是「加个 Adapter」，那三个耦合点都要拆。

本模块只做**加层**：类型化契约 + 能力声明。服务层的切换是后续步骤，
本步骤不改变任何既有行为。

三件事在这里定死：

1. **能力声明**（``EngineCapabilities``）：引擎说自己支持什么，服务层按
   能力决定行为。缺可选能力走诚实降级，缺强制能力启动期 fail-visible。
2. **擦除档位由服务层判定**（``EraseReceipt``）：引擎自报「我删干净了」
   不采信。档位由「引擎能力 + 服务层复核结果」共同决定 —— MemOS 的
   ``tree.py:410`` 把删除失败吞成 ``logger.warning``，这证明了为什么。
3. **原生能力不被抹平**（``native``）：Hindsight 的 ``reflect``、Graphiti
   的时间关系查询通过逃生舱调用，不被统一接口吃掉。

本模块是纯领域层：只依赖标准库。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from enum import Flag, StrEnum, auto
from typing import Any, Literal, NamedTuple, Protocol, runtime_checkable

from thinkback.domain.admission import AdmissionFilter
from thinkback.domain.proof import ScanRecord

#: 写入事件的中立类型。
#:
#: 不用 mem0 的 ``ADD``/``UPDATE``/``DELETE`` —— 那是 mem0 的事件词汇。
#: Hindsight 的 retain 只返回 id 列表，没有事件类型；Graphiti 的语义又是
#: 另一套（episode 覆盖重抽）。中立词汇让适配器去做翻译。
WriteKind = Literal["created", "updated", "removed"]

#: 记忆单元的生效状态。
#:
#: ``invalidated`` 是「记录还在但不可召回」（Hindsight 的
#: ``invalidated_memory_units`` 语义）。它与「不存在」是两回事：点查
#: miss 时会 fall back 到归档表，所以「查得到」不等于「可召回」。
MemoryState = Literal["active", "invalidated"]

#: 擦除档位（ADR-0001 的对外四档声明）。
#:
#: ``backup_expiry`` 在 Thinkback 里**没有机制**，不宣称（ADR-0001）。
#: 保留这个取值是为了让「引擎侧残留只能等过期」这件事有地方说，
#: 而不是被笼统地算成「逻辑删除」。
#:
#: ``processing_stopped`` 是 ADR-0026 的第五档（处理显式停止 + 可控位置全净
#: + 不可控位置已声明）。它与 ``domain/erase.py`` 的 ``ERASE_TIERS`` 是同一
#: 个集合 —— 两处曾分叉（引擎端口漏了这个取值），擦除回执的档位因此被
#: 类型系统挡下。现在两处对齐。
EraseTier = Literal["unreachable", "logical", "physical", "backup_expiry", "processing_stopped"]


class EngineCapabilities(Flag):
    """引擎能力声明。

    强制能力（缺了启动期硬失败）：``RETAIN`` / ``RECALL`` / ``SCOPED_ERASE``。
    判据是「没有它，Thinkback 对外声明的契约里有任何一项无法兑现」。

    可选能力（缺了走诚实降级）：其余全部。降级方式逐项写在
    ``docs/adr/0016-engine-pluggable-and-capability-declaration.md``。
    """

    #: 写入并抽取事实。
    RETAIN = auto()
    #: 语义检索。
    RECALL = auto()
    #: 按 ID 点查。回读校验（ADR-0015）的前提。
    #:
    #: 缺它则回读校验跳过，且擦除**不得**声明「物理擦除」—— 没有点查
    #: 就无法复核「真的删掉了」。
    POINT_LOOKUP = auto()
    #: 范围列举。重试对账用。
    BULK_LIST = auto()
    #: 单条与范围删除。
    SCOPED_ERASE = auto()
    #: 引擎侧历史（抽取历史 / 原始消息 / trace）的物理清理。
    #:
    #: 缺它则擦除档位封顶为 ``logical``，且必须声明残留位置与期限。
    HISTORY_PURGE = auto()
    #: 调用方接管抽取（自己给事实，不让引擎的 LLM 抽）。
    #:
    #: Thinkback 的归属校验与 ``extraction_mode=own`` 逃生舱依赖它。
    CALLER_EXTRACTION = auto()
    #: 分数分解可观测。
    #:
    #: ADR-0003 定了「引擎分数只在同一次查询内可比」，但仍要在能拿到
    #: 分解时拿（否则 BM25 与 entity 的贡献在服务侧不可观测）。
    SCORE_BREAKDOWN = auto()
    #: 检索含 **BM25 / 关键词分路**（不是纯向量）。
    #:
    #: 与 ``SCORE_BREAKDOWN`` 分开：后者是「能不能看到分解」，这一位是
    #: 「有没有第二路信号」。向量库分档的一部分（ADR-0019）：mem0 只在
    #: Milvus / Qdrant / Weaviate 实现 BM25，pgvector 没有 —— 选它时中文
    #: 垂类召回会退化成纯语义（ADR-0004 的历史教训）。
    HYBRID_KEYWORD_SEARCH = auto()
    #: 原生反思能力（Hindsight 的 ``reflect``）。
    NATIVE_REFLECT = auto()
    #: 原生时间关系查询（Graphiti 的时序图谱）。
    TEMPORAL_QUERY = auto()
    #: 能按**来源引用**列出引擎侧记录（ADR-0027）。
    #:
    #: 一轮对话抽出多条事实时，本地索引只留一条，其余是「暗数据」——
    #: 引擎侧有、本地没有。不按来源引用找，这些暗数据擦不干净，明文留在
    #: 向量库与引擎侧历史里，而擦除报「已完成」。
    #:
    #: 缺它则**按条/按会话擦除不能声明「物理擦除」**：找不到暗数据就
    #: 证明不了明文已消失（同 ``POINT_LOOKUP`` 的逻辑）。
    SOURCE_REF_LOOKUP = auto()
    #: 支持把过滤条件**拼进检索查询**，使过滤发生在 ANN 之前（ADR-0022 §5）。
    #:
    #: 这是准入层能否「不过滤 top-k 名额」的前提：先按 top-k 取回再裁剪，
    #: 会把名额浪费在越权记录上，裁剪后不够条数。
    #:
    #: 缺它则准入只能「取回后裁剪」—— 这是**真实的后端差异**，不是实现
    #: 瑕疵：不支持的后端在 GateMem 的 A 项（越权泄漏率）上先天吃亏。
    #:
    #: 注意：向量库的 metadata filter 只支持**顶层标量等值**，嵌套结构
    #: （如组列表）拼不进去 —— 授权标签因此必须扁平化落库。
    RETRIEVE_FILTERS_BEFORE_TOPK = auto()

    def missing(self, required: EngineCapabilities) -> EngineCapabilities:
        """返回 ``required`` 里本引擎缺的那部分。"""
        return required & ~self


#: 启动期必须校验的能力。缺任何一项即 fail-visible。
REQUIRED_CAPABILITIES: EngineCapabilities = (
    EngineCapabilities.RETAIN | EngineCapabilities.RECALL | EngineCapabilities.SCOPED_ERASE
)


class Language(StrEnum):
    """Thinkback 支持的语言。

    这里的枚举是**产品承诺的语言集**，不是「碰巧能用」的语言：每一种都要
    在抽取 / 分词 / 判定三条轴上各有明确的支持状态（ADR-0018）。

    简体与繁体**分列** —— 抽取侧要保持源字形（不归一化），归一化会丢掉
    「用户当时怎么写的」，且需要维护一张必然滞后的字形映射表。
    """

    SIMPLIFIED_CHINESE = "zh-Hans"
    TRADITIONAL_CHINESE = "zh-Hant"
    ENGLISH = "en"
    JAPANESE = "ja"


#: 语言能力矩阵：``语言 → (抽取支持, 分词支持, 判定支持)``。
#:
#: 三列**独立**，因为它们是三条不同的轴（ADR-0018）：
#:
#: - **抽取支持**：引擎的抽取指令能否保持该语言的源语言与源字形；
#: - **分词支持**：该语言的关键词检索分路能否真正命中（分词器 + BM25
#:   实现位置，见 ADR-0019 的向量库分档）；
#: - **判定支持**：槽位抽取与来源校验能否按该语言的策略工作。
#:
#: 缺哪一列就是缺哪一列，不含糊。**判定不支持的语言不会被错误地按中文
#: 规则判** —— 那样会大量误杀；判定会跳过，但归属校验的 ASCII 兜底仍生效。
LanguageSupport = tuple[bool, bool, bool]

LANGUAGE_CAPABILITY_MATRIX: Mapping[Language, LanguageSupport] = {
    # 抽取 / 分词 / 判定
    Language.SIMPLIFIED_CHINESE: (True, True, True),
    Language.TRADITIONAL_CHINESE: (True, True, True),
    # 英文内容判定：空白分词 + 小写化 + 英文停用词（见 domain/attribution.py）。
    Language.ENGLISH: (True, True, True),
    # 日语本阶段不做：判定支持=否是**声明过的缺口**，判定路径要跳过它。
    Language.JAPANESE: (True, True, False),
}


def language_support(language: Language) -> LanguageSupport:
    """该语言的三轴支持状态；未知语言返回全不支持。"""
    return LANGUAGE_CAPABILITY_MATRIX.get(language, (False, False, False))


class MissingCapabilityError(RuntimeError):
    """引擎缺强制能力，启动期硬失败。

    「硬失败」是刻意的：缺 ``SCOPED_ERASE`` 意味着服务无法兑现任何一档
    擦除承诺（ADR-0001），而缺 ``RECALL`` 意味着召回路径根本不可用。
    这两种情况**静默启动**的后果是：服务看起来健康，调用方却在生产里
    才发现擦除报「已完成」但原文还在 —— 那是合规事故，不是可用性问题。
    """

    def __init__(self, engine_id: str, missing: EngineCapabilities) -> None:
        self.engine_id = engine_id
        self.missing = missing
        names = ", ".join(sorted(_capability_names(missing)))
        super().__init__(
            f"引擎 {engine_id!r} 缺少强制能力：{names}。"
            f"缺任一项都无法兑现 Thinkback 对外的记忆契约，必须在启动期暴露而不是运行时。"
        )


def _capability_names(capabilities: EngineCapabilities) -> list[str]:
    """把能力位翻成名字列表（按声明顺序）。"""
    names: list[str] = []
    for member in EngineCapabilities:
        if member in capabilities and member.name is not None:
            names.append(member.name)
    return names


def validate_required_capabilities(
    engine_id: str,
    capabilities: EngineCapabilities,
    *,
    required: EngineCapabilities = REQUIRED_CAPABILITIES,
) -> None:
    """启动期校验强制能力；缺了就抛 ``MissingCapabilityError``。

    放在启动期而不是运行时：缺能力的引擎会让服务**看起来**健康，
    直到第一次擦除或第一次召回才暴露 —— 那时可能已经有数据写进去了。
    """
    missing = capabilities.missing(required)
    if missing:
        raise MissingCapabilityError(engine_id, missing)


def validate_service_engine_capabilities(service: Any) -> str:
    """校验一个 ``MemoryService`` 实例的引擎强制能力；返回 engine_id。

    **每个装配入口都要调**：FastAPI 的 lifespan（``api/app.py``）与 MCP 进程
    （``mcp/__main__.py``）各自起服务，原来只有前者校验 —— 缺强制能力的引擎
    能通过 MCP 正常起来，擦除承诺无法兑现却没人拦（2026-12-27 补上）。

    从 service 读而不是从 engine 读：``MemoryService.engine_capabilities`` 跟着
    当前 engine 走（backend 被替换后能力声明会跟着变），直接从 service 取
    不会与降级判定用的那一份分叉。
    """
    capabilities = getattr(service, "engine_capabilities", None)
    if not isinstance(capabilities, EngineCapabilities):
        capabilities = EngineCapabilities(0)
    backend = getattr(service, "backend", None)
    engine_id = getattr(backend, "engine_id", None) or type(backend).__name__
    validate_required_capabilities(str(engine_id), capabilities)
    return str(engine_id)


class EngineScope(NamedTuple):
    """引擎侧的隔离范围。

    对应 Thinkback 的 ``user_id`` + ``memory_scope_id``。``namespace``
    是引擎侧的历史分区（mem0 按它存原始消息，**没有 session 维度**）。
    """

    user_id: str
    memory_scope_id: str
    namespace: str = ""

    @classmethod
    def unscoped(cls) -> EngineScope:
        """一个**明确不代表任何作用域**的范围。

        用于「按记录 ID 操作、作用域不参与判断」的操作（改单条记录、
        删单条记录）。旧路径同样不带作用域——mem0 的 ``update`` /
        ``delete`` 都按记录 ID 走，隔离由服务层保证。

        **为什么不用空字符串冒充**：空 ``user_id`` 看起来像「某个真实但
        忘了填的作用域」，而这里要表达的是「**这里没有作用域这回事**」。
        引擎实现方看到 ``user_id == ""`` 就知道该操作不带范围约束。
        """
        return cls(user_id="", memory_scope_id="", namespace="")


class WriteEvent(NamedTuple):
    """一次写入的结果。

    取代 mem0 的 ``{"id": ..., "memory": ..., "event": "ADD"}`` 字典 ——
    那个字典没有任何类型约束，形状靠 docstring 约定。
    """

    #: 引擎侧的记录 ID。空串表示引擎没有给 ID（合成记录）。
    memory_id: str
    #: 事实正文。
    text: str
    #: 这次写入对这条记录做了什么。
    kind: WriteKind = "created"
    #: 记录的生效状态。
    state: MemoryState = "active"
    #: 溯源引用（引擎给出的原始事件标识），没有就是空元组。
    source_refs: tuple[str, ...] = ()
    #: 引擎侧带回来的元数据（mem0 的 ``metadata`` 字典）。
    #:
    #: **必须有**：重试对账（``_prefetch_backend_events``）要从中读
    #: ``source_refs`` 才能把上次写入的事实找回来 —— 少了它，重试会
    #: 重复抽取并重复计费。引擎不返回时为空字典。
    metadata: Mapping[str, Any] = {}


#: 引擎给出的**重排分**在 ``breakdown`` 里的键（ADR-0038）。
#:
#: 只有引擎自己给了这个键，才认为它做了「这个候选与本次查询更相关」的判断。
#: 服务层不自己编相关性判断 —— 那会是「看起来有排序、其实是我们猜的」。
RERANK_SCORE_KEY = "reranker_score"


class RecallHit(NamedTuple):
    """一条召回结果。

    ``score`` 允许是 ``None``：ADR-0003 定了引擎分只在同一次查询内可比，
    引擎不给绝对分时不能伪造一个 —— 服务层可以叠加有业务含义的信号重排
    （当前事实优先、信任等级、数据分类、类型预算），但不改写引擎分数的
    量纲。
    """

    #: 引擎侧的记录 ID。
    memory_id: str
    #: 事实正文。
    text: str
    #: 引擎给的分数；引擎不给绝对分时为 None。
    score: float | None = None
    #: 分数分解（semantic / bm25 / graph / temporal 各路贡献）。
    #: 引擎不提供时为 None —— 不是空字典，空字典会掩盖「没有分解」。
    breakdown: Mapping[str, float] | None = None
    #: 溯源引用。
    source_refs: tuple[str, ...] = ()
    #: 引擎侧带回来的元数据（mem0 的 ``metadata`` 字典）。
    #:
    #: 服务层要从里面读 ``memory_type`` 与 ``data_classification``
    #: （上下文装配时带上类型与分类），所以它**不能被端口丢掉**。
    #: 引擎不返回时为空字典。
    metadata: Mapping[str, Any] = {}


class EraseReceipt(NamedTuple):
    """一次擦除的回执。

    档位（``tier_achieved``）**由服务层判定并填入**，不是引擎自报。
    引擎返回的是「我删了哪些 ID、清了多少行」，档位是「这件事对用户
    意味着什么」—— 那是治理层的判断。
    """

    #: 擦除范围。
    scope: Literal["MEMORY", "SESSION", "ALL"]
    #: 被擦除的记录 ID。
    memory_ids: tuple[str, ...]
    #: 引擎侧实际清理的历史行数（fact 抽取历史 / 原始消息 / trace）。
    engine_rows_purged: int
    #: 服务层复核的结果：目标记录确实查不到了。
    #:
    #: None = 没复核（引擎没有 POINT_LOOKUP 能力，或调用方没要求复核）。
    #: False = 复核发现还在 —— 谎报已擦除是合规事故，档位必须下调。
    residual_verified: bool | None
    #: 实际达成的擦除档位。由服务层按「能力 + 复核」填入。
    tier_achieved: EraseTier = "logical"
    #: 清理掉的**抽取历史**行数（与 ``message_rows`` 分开）。
    #:
    #: 分开是因为两者的**对外语义不同**：抽取历史里存的是「抽取后的事实」，
    #: 原始消息里存的是「用户原话」——擦除审计要分别报两个数
    #: （``engine_history_rows_deleted`` 与 ``engine_message_rows_deleted``），
    #: 合并成一个数会让审计说不出「清掉的是哪一类」。
    history_rows: int = 0
    #: 清理掉的**原始消息**行数。
    message_rows: int = 0


@runtime_checkable
class MemoryEngine(Protocol):
    """引擎中立端口。

    与旧的 ``MemoryBackend`` 的关系：本协议是**目标形态**，
    ``Mem0LibraryMemoryBackend`` 通过 ``Mem0EngineAdapter`` 适配到它。
    服务层切过来是后续步骤（ADR-0016 第 3 步）。
    """

    @property
    def engine_id(self) -> str:
        """引擎标识（``"mem0"`` / ``"hindsight"`` / …），用于日志与审计。"""
        ...

    @property
    def capabilities(self) -> EngineCapabilities:
        """本引擎支持哪些能力。"""
        ...

    def retain(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        scope: EngineScope,
        metadata: Mapping[str, Any] | None = None,
        instructions: str | None = None,
        caller_extracted: bool = False,
    ) -> list[WriteEvent]:
        """写入若干条消息，返回引擎侧的写入结果。

        ``instructions`` 是本次写入的抽取指令（Thinkback 在服务侧拼好，
        ADR-0014）。引擎每次写入只能带一份指令，且是覆盖配置级默认值，
        所以全局默认与类型指令由 Thinkback 拼好再传。

        ``caller_extracted=True`` 表示**调用方自己抽好了事实**，引擎不要
        再抽一遍。这对应 ``CALLER_EXTRACTION`` 能力，是 Thinkback 的
        归属校验与 ``extraction_mode=own`` 逃生舱依赖的语义。
        **引擎必须原样尊重它** —— 声明了该能力却在实现里忽略它，
        会让调用方抽好的事实被引擎的 LLM 二次抽取（结果不是「多抽了一点」，
        是**抽出来的内容不受归属校验保护**）。

        **端口不接受 ``expiration_date``**（ADR-0016 §4）：保留期是治理语义，
        「到期先不可达、宽限期满后物理删除」由服务层与保留期作业执行
        （ADR-0010）。委托给引擎等于把治理承诺外包 —— 各引擎的 TTL 语义
        完全不同（mem0 只 hide 不 delete、Hindsight 没有 per-memory TTL），
        而「到期」在 Thinkback 侧是**当天结束即过期**（比 mem0 严格一天）。

        到期日仍然随 ``metadata`` 落库（``metadata["expires_at"]``）——
        那是 Thinkback 自己的账，本地索引、召回过滤与保留期作业都读它。
        """
        ...

    def recall(
        self,
        query: str,
        *,
        scope: EngineScope,
        limit: int,
        admission_filter: AdmissionFilter | None = None,
    ) -> list[RecallHit]:
        """语义检索：按 query 在 scope 内找最相关的 limit 条记忆。

        ``admission_filter`` 是**准入条件**（ADR-0022）：必须在 ANN 检索
        **之前**生效。引擎若不支持，**不得**声明
        ``RETRIEVE_FILTERS_BEFORE_TOPK`` 能力位。

        引擎侧可以把它落成一次查询（支持 ``$or`` 的后端）或多次查询
        （只支持标量等值的后端，每组一次）—— 两种形态下过滤都发生在
        ANN 之前。
        """
        ...

    def update(self, memory_id: str, data: str, *, scope: EngineScope) -> None:
        """改一条已有记录的内容。

        Thinkback 的「人工编辑单条长期记忆」走这条路径（ADR-0011 的
        ``UPDATE_MEMORY`` 操作）。**它不能被端口抹平**：有的引擎能改单条
        记录，有的只能「删了重写」—— 后者对服务层是可接受的降级
        （语义一样，只是换了实现），但引擎必须**说清楚**自己是哪一种，
        否则服务层无法判断「改完再读回来是不是新内容」。
        """
        ...

    def point_lookup(self, memory_id: str, *, scope: EngineScope) -> WriteEvent | None:
        """按 ID 点查一条记录；不存在返回 ``None``。

        回读校验（ADR-0015）与擦除复核都靠它。
        """
        ...

    def bulk_list(self, *, scope: EngineScope, limit: int) -> list[WriteEvent]:
        """列出 scope 内的记录。重试对账用。"""
        ...

    def list_by_source_refs(
        self, *, scope: EngineScope, round_ids: Sequence[str]
    ) -> tuple[WriteEvent, ...]:
        """列出引擎侧**属于这些轮次**的全部记录。

        为什么需要它（ADR-0027）：一轮对话进引擎后会抽出**多条**事实，
        但 Thinkback 只把其中一条写进本地索引 —— 其余的是「暗数据」
        （抽取成功、索引失败或未入选）。按条/按会话擦除若只删本地索引里
        的 ID，暗数据会留在向量库与引擎侧历史里，**明文没删干净，而擦除
        报「已完成」**。

        引擎侧的记录带着 ``source_refs``（Thinkback 写入时落的来源引用），
        所以「属于这轮」是**可判定的**，不需要猜。

        **返回空元组与「确实没有」是两回事**：引擎不支持这项能力时也返回
        空元组。调用方必须用 ``SOURCE_REF_LOOKUP`` 能力位区分，不能把
        「不支持」当成「已删干净」—— 那会让擦除在引擎不支持时谎报完成。

        **截断要如实报告**：引擎单次列出的记录数有上限。实现列到的条数
        达到该上限时，必须抛异常而不是返回截断的子集 —— 调用方把异常
        当作「无法证明已删」，擦除会失败重试；返回截断子集会让擦除
        谎报完成。
        """
        ...

    def erase(self, memory_ids: Sequence[str], *, scope: EngineScope) -> EraseReceipt:
        """删除指定记录。

        返回的回执里的 ``tier_achieved`` **不采信** —— 服务层按能力与
        复核结果重新判定。
        """
        ...

    def delete_scope(self, *, scope: EngineScope) -> tuple[str, ...]:
        """删掉某个作用域下的**全部**记录，返回被删的记录 ID。

        ALL 范围擦除用它——它必须覆盖「本地索引里没有对应行」的暗数据
        （抽取后索引失败的记录）。只按本地索引逐条删会留下不可管理的残留，
        而那些残留的原文还留在引擎侧历史里。

        **返回 ID 而不是条数**：调用方要按这些 ID 清引擎侧历史
        （mem0 的 delete 会把原文写进 history 表）。

        引擎不支持时返回空元组 —— 调用方据此判定「没删掉任何东西」。
        """
        ...

    def purge_residue(
        self,
        *,
        scope: EngineScope,
        memory_ids: Sequence[str],
        message_texts: Sequence[str],
        purge_all_messages: bool,
    ) -> EraseReceipt:
        """物理清理引擎侧残留：事实抽取历史 + 原始消息。

        引擎不支持时返回 ``engine_rows_purged=0`` 的回执 —— 服务层据此
        把档位封顶为 ``logical``。
        """
        ...

    def scan_residue(
        self,
        *,
        scope: EngineScope,
        memory_ids: Sequence[str],
        message_texts: Sequence[str],
        purge_all_messages: bool,
    ) -> ScanRecord:
        """真实复核引擎侧历史 / 原始消息里是否还有目标残留（ADR-0024）。

        返回三态里的真实结论：扫不了就是 ``not_scannable``，不能拿
        ``purge_residue`` 的计数冒充「扫过没找到」。引擎没有这项扫描能力
        时由适配器返回 ``not_scannable``，而不是假装干净。
        """
        ...

    def native(self, capability: EngineCapabilities, **kwargs: Any) -> Any:
        """调用引擎的原生能力，不被统一接口抹平。

        Hindsight 的 ``reflect``、Graphiti 的时间关系查询走这里。
        引擎没有该能力时抛 ``NotImplementedError``。
        """
        ...
