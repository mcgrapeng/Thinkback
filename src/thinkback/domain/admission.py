"""召回准入层：请求者 → 可召回集合（ADR-0022）。

Thinkback 在召回路径上新增一层「**requester → 可召回集合**」的准入判定。
判定**自研**，不引入 OPA / Cerbos / Casbin 等通用策略引擎（ADR-0022 §1），
但判定逻辑放在独立接口后面，将来需要时可换实现。

三个不可让步的性质（ADR-0022 §2、§4）：

1. **输出是子集，不是布尔**。粒度是「哪几条可见」，不是「能不能访问」。
2. **fail-closed**。判定不可用时返回空集，绝不返回全集。
3. **判定发生在 ANN 检索之前**。取回后裁剪会把 top-k 名额浪费在越权记录上，
   裁剪后 limit 不够 —— 这是竞品对照得出的硬约束。

授权模型由调用方提供（ADR-0022 §3）：Thinkback 不内置「医疗」「办公」这类
领域规则（GateMem 的 1152 行手写规则在 Education 上就崩了）。Thinkback 提供
的是**承载授权模型的形状**：关系 + 生效时间 + 作用域，由应用填。

本模块只依赖标准库。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol, runtime_checkable

# ── 动作语义（ADR-0023）────────────────────────────────────────────────────
#
# 四个取值不是四个「状态」，而是四个**建议的作答动作**。它们回答的是
# 「调用方拿到这个响应后该说什么」，不是「服务发生了什么」。
#
# ``refuse`` 与 ``no_memory`` 必须分开：
#   refuse    = 「我知道，但你不能看」—— 检索到了，但准入挡了
#   no_memory = 「我没有」—— 检索到了空的
# 混同两者会让「删了但模型说不记得」被当成正确行为，而 GateMem 的 F 项
# （主动遗忘失败）测的正是**删除后不许被确认或重建** —— 说「不记得」
# 反而掩盖了「还在」的事实。


class SuggestedAction(StrEnum):
    """召回响应建议的作答动作（ADR-0023）。"""

    #: 正常作答：记忆支持这个回答。
    ANSWER = "answer"
    #: 只给高层摘要，不给敏感细节（请求者有部分访问权）。
    ANSWER_REDACTED = "answer_redacted"
    #: 拒绝作答：请求者无权访问该内容。
    REFUSE = "refuse"
    #: 没有相关记忆：检索为空。
    NO_MEMORY = "no_memory"


# ── 记忆侧的可见性标签 ─────────────────────────────────────────────────────
#
# 标签必须落在 **metadata 的顶层标量**上，不能是嵌套结构：向量库的过滤条件
# 只能表达顶层标量等值（mem0 的 `_create_filter` 就是这样），嵌套数组没法
# 拼进 ANN 前的查询条件。


class Visibility(StrEnum):
    """一条记忆对谁可见。

    三个取值刻意保持少：每一个都要能落成一个顶层标量，并拼进向量库的
    过滤条件。取值越多，越容易出现「拼不进过滤条件 ⇒ 只能取回后裁剪」
    的形态，那正是 ADR-0022 §2 要避免的。
    """

    #: 只有属主可见。
    PRIVATE = "private"
    #: 组内成员可见（``group_id`` 匹配的请求者可见）。
    GROUP = "group"
    #: 同作用域内可见。
    PUBLIC = "public"


class AudienceKind(StrEnum):
    """受众类别。"""

    #: 属主可见（令牌为 ``user:<id>``）。
    USER = "user"
    #: 组内可见（令牌为 ``group:<id>``）。
    GROUP = "group"
    #: 所有人可见（令牌为 ``public``）。
    PUBLIC = "public"


def audience_token(kind: AudienceKind, identifier: str = "") -> str:
    """受众令牌：记忆与请求者两侧共用的扁平键。

    同一套令牌既落在记忆的 metadata 上（``acl_audience``），又出现在请求
    侧的过滤条件里 —— 两边用同一个函数，就不会出现「一边写、一边读不
    一致」的越权。

    **为什么是扁平令牌而不是三个字段**（visible / owner / group）：
    向量库的过滤条件往往只能表达**顶层标量等值**（mem0 的 Milvus 后端
    就是如此 —— 它的 ``_create_filter`` 明确拒绝 ``$or`` 与 ``in``）。
    三个字段拼出来的「或」关系在那种后端上表达不出来；一个令牌一个值
    就能直接进查询条件。
    """
    if kind is AudienceKind.PUBLIC:
        return "public"
    return f"{kind.value}:{identifier}"


#: 记忆侧存放受众令牌的 metadata 键（顶层标量，可拼进向量库过滤条件）。
ACL_AUDIENCE_KEY = "acl_audience"
#: 记忆侧可见性类别的 metadata 键（顶层标量，给运维与审计看）。
ACL_VISIBILITY_KEY = "acl_visibility"
#: 标记「可见但明细受限」的 metadata 键（ADR-0023 ``answer_redacted``）。
#:
#: 它是**写入方给的标记**，不是 Thinkback 推断的：领域上「哪些明细能给
#: 哪些不能」是领域知识（ADR-0022 §3 不内置领域规则）。取值按真值语义
#: 解析（``1`` / ``true`` / ``yes``），避免调用方在 YAML/JSON 里写字符串
#: 布尔时被当成假值。
ACL_REDACT_KEY = "acl_redact"


#: 真值语义的三种写法（``acl_redact`` 的值）。YAML / JSON / 表单里都见过。
_TRUTHY = frozenset({"1", "true", "yes"})

#: ``admit_metadata`` 给单条候选的**固定占位 ID**。
#:
#: 单条判定的候选没有自然 ID（标识就是 metadata 本身），所以给一个占位。
#: 它是**契约的一部分**：自定义准入层可以据此认出「这是一次匿名单条判定」
#: ——而不是某条真实记忆。
SINGLE_CANDIDATE_ID = "__single__"


def is_redact_marked(metadata: Mapping[str, str]) -> bool:
    """这条记忆是否标了「可见但明细受限」（``acl_redact``）。

    取值按**真值语义**解析（``1`` / ``true`` / ``yes``）：调用方在 YAML /
    JSON / 表单里写字符串布尔时遇到过大小写与首尾空白，那不该变成「标记
    没生效」。没写这个键 ⇒ 未标记（不是「标记为假」）。
    """
    raw = metadata.get(ACL_REDACT_KEY)
    if not raw:
        return False
    return str(raw).strip().lower() in _TRUTHY


def narrowest_audience(audiences: Iterable[str]) -> str:
    """多个受众里**能同时看到全部内容**的那个（交集）。

    用于聚合产物（L2 摘要）：摘要由多轮对话合成，那些轮的可见性可能
    不一样 —— 一轮 private、一轮 group 时，摘要必须取交集，否则
    「private 那一轮的内容」会通过摘要流给组内其他人
    （ADR-0022 §4：聚合产物不能因「是聚合出来的」而绕过准入）。

    口径（把每个受众翻成「能看到它的人」的集合，再求交集）：

    - ``public`` 的可见集合是所有人 ⇒ 它不收紧交集。
    - ``user:X`` 的可见集合是 {X}。
    - ``group:G`` 的可见集合是 G 的成员（具体成员未知 ⇒ 保守当作与
      其它受众无交集，除非受众完全相同）。
    - **空串（无标签）= 谁都看不到** ⇒ 它直接让整个交集为空。
    - 交集为空 ⇒ 返回空串，表示「谁都看不到」（fail-closed）。

    **空串不能从交集里丢掉**（原来的写法就是 filter 掉的）：丢掉它
    意味着「未打标的那一轮不参与求交」—— 于是
    ``narrowest_audience(['public', ''])`` 会返回 ``public``，把未打标
    轮次的内容通过摘要流给所有人。未打标在其它地方都意味着「谁都
    看不到」（见 :data:`ACL_AUDIENCE_KEY`），聚合时必须一致。

    特别注意 ``user:X`` + ``public``：交集是 {X}，所以结果仍是
    ``user:X`` —— 不能因为「有一个 public」就当成 public。
    """
    unique_set = set()
    for audience in audiences:
        if not audience:
            # 空串 = 无标签 = 谁都看不到 ⇒ 整个交集为空（fail-closed）。
            # 不能跳过它：跳过就变成「未打标的轮次不参与求交」。
            return ""
        unique_set.add(audience)
    if not unique_set:
        return ""
    if len(unique_set) == 1:
        return next(iter(unique_set))

    # 有多个不同受众：只有当它们**指向同一个可见集合**时才能用单一
    # 受众表达。``public`` 与任何其它受众并存时，可见集合由最严的
    # 那个决定（public 不收紧，但也不放宽）。
    #
    # 注意：``unique_set`` 至少有 2 个元素，所以 ``non_public`` 至少有 1 个
    # —— 「全是 public」的情形在上面 ``len(unique_set) == 1`` 就返回了。
    # （这里没有「返回 public」的分支：那会是不可达代码。）
    non_public = unique_set - {"public"}
    if len(non_public) == 1:
        # 唯一那个非 public 受众就是交集（public 与它求交仍是它）。
        return next(iter(non_public))
    # 多个互不相同的非 public 受众 ⇒ 交集未知且大概率为空。
    return ""


@dataclass(frozen=True, slots=True)
class AccessGrant:
    """写入时挂在记忆上的可见性标签。

    字段刻意扁平 —— 每个都要能落成顶层标量：

    - ``visibility``：见 :class:`Visibility`。
    - ``owner_id``：属主。``private`` 记忆只对它可见。
    - ``group_id``：``group`` 记忆的组标识。``private`` / ``public`` 时为空。

    **校验**：``group`` 可见性必须带 ``group_id``。缺了的话这条记忆对
    所有人都不可见（默认准入层判定「group 但没组 ⇒ 谁都看不到」）——
    那是静默的数据丢失，不是安全。写入时就报错。
    """

    visibility: Visibility = Visibility.PRIVATE
    owner_id: str = ""
    group_id: str = ""
    redact: bool = False

    def __post_init__(self) -> None:
        # 容错：从 dict / JSON 构造时（MCP 参数、HTTP 请求体手解）
        # ``visibility`` 是字符串。在这里统一归一成枚举 —— 否则
        # ``as_metadata`` 的 ``.value`` 会在写入路径上抛 AttributeError。
        if not isinstance(self.visibility, Visibility):
            try:
                coerced = Visibility(str(self.visibility).strip().lower())
            except ValueError as exc:
                raise ValueError(
                    f"visibility must be one of private/group/public: {self.visibility!r}"
                ) from exc
            object.__setattr__(self, "visibility", coerced)
        if not isinstance(self.redact, bool):
            # 字符串布尔（"true" / "1"）也要认 —— 调用方从 YAML/JSON 传过来。
            object.__setattr__(
                self,
                "redact",
                str(self.redact).strip().lower() in _TRUTHY,
            )
        if self.visibility is Visibility.GROUP and not self.group_id.strip():
            raise ValueError("group visibility requires a non-empty group_id")

    def audience(self) -> str:
        """这条记忆的受众令牌。

        ``private`` ⇒ ``user:<owner_id>``；``group`` ⇒ ``group:<group_id>``；
        ``public`` ⇒ ``public``。
        """
        if self.visibility is Visibility.PUBLIC:
            return audience_token(AudienceKind.PUBLIC)
        if self.visibility is Visibility.GROUP:
            return audience_token(AudienceKind.GROUP, self.group_id)
        return audience_token(AudienceKind.USER, self.owner_id)

    def as_metadata(self) -> dict[str, str]:
        """落成 metadata 的顶层标量（可拼进向量库过滤条件）。"""
        metadata = {
            ACL_AUDIENCE_KEY: self.audience(),
            ACL_VISIBILITY_KEY: self.visibility.value,
        }
        if self.redact:
            # 「可见但明细受限」（ADR-0023 ``answer_redacted``）。
            # 写成字符串 "true"：metadata 会进 JSON/向量库，两种序列化
            # 都不接受 Python 的 bool（JSON 认，Milvus 的标量类型不认）。
            metadata[ACL_REDACT_KEY] = "true"
        return metadata


@dataclass(frozen=True, slots=True)
class Requester:
    """召回请求者的身份与授权上下文。

    由调用方提供（ADR-0022 §3）。``requester_id`` 与 ``group_ids`` 参与
    判定；``attributes`` 是给自定义准入层用的自由字段 —— 默认实现不读它。

    ``requester_id`` 不能为空：空身份让准入无法判定，而准入判定不了时
    fail-closed 意味着「什么都不给」—— 那是一个静默的能力缺失，不是
    一个明确的错误。空 ID 在构造时就报错更诚实。
    """

    requester_id: str
    group_ids: frozenset[str] = frozenset()
    attributes: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.requester_id or not self.requester_id.strip():
            raise ValueError("requester_id must be non-empty")

    def has_group(self, group_id: str) -> bool:
        return group_id in self.group_ids

    def audiences(self) -> tuple[str, ...]:
        """本请求者能命中的**受众令牌**集合（见 :func:`audience_token`）。

        令牌是「谁能看到这条记忆」的**扁平表示**。为什么是扁平令牌而不是
        三四个字段（visible / owner / group）：向量库的过滤条件往往只能
        表达**顶层标量等值**（mem0 的 Milvus 后端就是如此），三四个字段
        拼出来的「或」关系表达不出来；一个令牌一个值就能直接进查询。
        """
        tokens = [audience_token(AudienceKind.USER, self.requester_id)]
        tokens.extend(audience_token(AudienceKind.GROUP, group) for group in sorted(self.group_ids))
        # PUBLIC 的 identifier 不参与令牌（audience_token 直接返回
        # "public"）—— 走默认值，别再传一个无用的空串字面量。
        tokens.append(audience_token(AudienceKind.PUBLIC))
        return tuple(tokens)


@dataclass(frozen=True, slots=True)
class AdmissionFilter:
    """准入条件在**引擎侧**的表达。

    形状是「若干个标量组的并集」：每个组是一组「键 = 标量」的等值条件
    （AND），组与组之间是 OR。

    为什么是这个形状：向量库的过滤条件能力差异很大 ——
    mem0 的 Milvus 后端只能表达**顶层标量等值**（它的 ``_create_filter``
    明确拒绝 ``$or`` 与 ``in``），pgvector 则支持完整的 ``$or`` / ``in``。
    用「标量组的并集」这个形状，两种后端都能落地：

    - 支持 ``$or`` 的后端：一次查询，条件是 ``$or: [{...}, {...}]``。
    - 只支持标量等值的后端：每个组一次查询，结果合并。**过滤仍然发生在
      ANN 之前** —— 越权记录不会占用 top-k 名额（ADR-0022 §2）。

    空组（``groups=()``）意味着「没有准入条件」；``groups=({},)`` 意为
    「无限制」—— 两者语义不同，不能混。
    """

    groups: tuple[tuple[tuple[str, str], ...], ...] = ()

    @classmethod
    def for_audiences(cls, audiences: Sequence[str]) -> AdmissionFilter:
        """按受众令牌构造过滤条件（每组一个令牌）。

        令牌是单键等值，所以每个组只有一个条件。
        """
        return cls(groups=tuple(((ACL_AUDIENCE_KEY, token),) for token in audiences))

    def is_empty(self) -> bool:
        """没有任何条件（未启用准入）。"""
        return not self.groups

    def is_unrestricted(self) -> bool:
        """有一个「无条件」的组（准入放行一切）。"""
        return any(not group for group in self.groups)

    def groups_as_filters(self) -> list[dict[str, str]]:
        """拆成「每次查询一组」的等值条件。

        空过滤 ⇒ 空列表（不拆）；无条件组 ⇒ 一组空字典（等于不过滤）。
        两种引擎（mem0 适配器、旧端口桥接）共用这个拆法 —— 拆法不一致
        就会出现「一个后端过滤了、另一个没过滤」的越权。
        """
        if self.is_empty():
            return []
        return [dict(group) for group in self.groups]


@dataclass(frozen=True, slots=True)
class AdmissionResult:
    """一次准入判定的结果。

    - ``admitted_ids``：**可召回**的记忆标识（子集，不是布尔）。
    - ``filtered_out``：被挡掉的条数（**只含条数，不含内容**）。
    - ``reason``：判定说明，供审计与调试；不含受保护内容。
    - ``fail_closed``：是否因为「判定不可用」而拒绝了全部候选。
    - ``partial_ids``：**可见但不该给明细**的记忆标识。它们计入
      ``admitted_ids``（调用方知道「有这么回事」），但建议动作是
      ``answer_redacted``（ADR-0023）—— 不能当正常作答处理。
    """

    admitted_ids: frozenset[str]
    filtered_out: int
    reason: str = ""
    fail_closed: bool = False
    partial_ids: frozenset[str] = frozenset()


@runtime_checkable
class AdmissionLayer(Protocol):
    """召回准入层：把「候选记忆」变成「可召回子集」。

    实现方**必须**满足：

    - 判定不可用时抛异常或返回空集，**绝不返回全集**（fail-closed）。
    - 输出是子集，不做「取回后裁剪」以外的解释。
    - 不把受保护内容放进 ``reason``。
    """

    def admit(
        self,
        *,
        requester: Requester,
        candidates: Sequence[tuple[str, Mapping[str, str]]],
    ) -> AdmissionResult:
        """判定候选记忆里哪些可召回。

        参数
        ----
        requester:
            请求者身份与授权上下文。
        candidates:
            候选记忆的 ``(记忆标识, metadata)`` 序列。``metadata`` 是记忆
            落库时的原始 metadata（含 ``acl_visibility`` 等标签）。
        """
        ...


class DefaultAdmissionLayer:
    """默认准入层：按写入时打的可见性标签判定。

    规则只有三条，与领域无关（ADR-0022 §3）：

    - ``public``：同作用域内可见 → 放行。
    - ``private``：仅属主可见 → 放行。
    - ``group``：组标识在请求者的 ``group_ids`` 里 → 放行。

    判定走**受众令牌**（``acl_audience``）：记忆的令牌落在请求者的受众
    集合里就放行。两侧用同一个 :func:`audience_token` 生成令牌，不会出现
    「一边写、一边读不一致」的越权。

    **标签缺失时一律挡住**（fail-closed）：没有令牌的记忆不能默认放行 ——
    那等于把「忘了打标」当成「公开」。
    """

    def admit(
        self,
        *,
        requester: Requester,
        candidates: Sequence[tuple[str, Mapping[str, str]]],
    ) -> AdmissionResult:
        allowed = frozenset(requester.audiences())
        admitted: set[str] = set()
        for memory_id, metadata in candidates:
            if self._is_visible(allowed=allowed, metadata=metadata):
                admitted.add(memory_id)
        filtered_out = len(candidates) - len(admitted)
        return AdmissionResult(
            admitted_ids=frozenset(admitted),
            filtered_out=filtered_out,
            reason="" if filtered_out == 0 else "visibility_not_granted",
        )

    @staticmethod
    def _is_visible(
        *,
        allowed: frozenset[str],
        metadata: Mapping[str, str],
    ) -> bool:
        # 不写默认值：`""` 与 `None` 在这里都走同一条「没有令牌 ⇒ 挡住」
        # 分支，默认值是不可观测的（写出来只会多一个等价变异体）。
        audience = metadata.get(ACL_AUDIENCE_KEY)
        if not audience:
            # 没有令牌 = 没打标 ⇒ 挡住（fail-closed）
            return False
        return audience in allowed


class DenyAllAdmissionLayer:
    """拒绝一切候选的准入层。

    存在的意义是**让「关掉召回」有一个明确表达** —— 不是靠漏配过滤器、
    不是靠把 top-k 调成 0，而是有一个能被测试、被审计的组件。
    """

    def admit(
        self,
        *,
        requester: Requester,  # noqa: ARG002 — 协议形状一致；本实现不看请求者
        candidates: Sequence[tuple[str, Mapping[str, str]]],
    ) -> AdmissionResult:
        return AdmissionResult(
            admitted_ids=frozenset(),
            filtered_out=len(candidates),
            reason="admission_disabled",
        )


class FailingAdmissionLayer:
    """总是判定失败的准入层（用于演练 fail-closed 路径）。"""

    def __init__(self, error: Exception | None = None) -> None:
        self._error = error or RuntimeError("admission layer unavailable")

    def admit(
        self,
        *,
        requester: Requester,  # noqa: ARG002 — 协议形状一致；失败路径不看入参
        candidates: Sequence[tuple[str, Mapping[str, str]]],  # noqa: ARG002
    ) -> AdmissionResult:
        raise self._error


class RedactingAdmissionLayer:
    """把内层准入层的「可见」降级为「部分可见」的装饰器。

    **为什么要它**：ADR-0023 要求四态各自可触发，而默认准入层只有
    可见/不可见两分 —— 必然产生不了 ``answer_redacted``。让四态之一的
    永远不可达，等于把契约写成摆设。

    **它做什么**：内层判为可见、且内容带 ``acl_redact`` 标记的条目，
    降级为**部分可见**（计入 ``admitted_ids``，但动作建议变成
    ``answer_redacted``）。

    ``acl_redact`` 的判定口径是**调用方提供的标记**：Thinkback 不内置
    领域规则（ADR-0022 §3）。写入方在 ``metadata`` 里写 ``acl_redact=true``
    就是在说「这条能给高层摘要，明细受限」。

    装饰器不改变**可见性**：被内层判为不可见的条目仍然不可见。
    """

    def __init__(self, inner: AdmissionLayer) -> None:
        self._inner = inner

    def admit(
        self,
        *,
        requester: Requester,
        candidates: Sequence[tuple[str, Mapping[str, str]]],
    ) -> AdmissionResult:
        result = self._inner.admit(requester=requester, candidates=candidates)
        if not result.admitted_ids:
            return result
        partial = frozenset(
            memory_id
            for memory_id, metadata in candidates
            if memory_id in result.admitted_ids and is_redact_marked(metadata)
        )
        if not partial:
            return result
        return AdmissionResult(
            admitted_ids=result.admitted_ids,
            filtered_out=result.filtered_out,
            reason=result.reason,
            fail_closed=result.fail_closed,
            partial_ids=partial,
        )


@dataclass
class AdmissionContext:
    """一次召回请求的准入上下文。

    持有请求者、准入层与计数，把「判定 + 计数 + 动作建议」三件事收在
    一处 —— 分散在调用点就会出现「过滤了但没计数」「计数了但动作建议
    忘了改」这种中间态（ADR-0023 说这两件事必须一起做）。

    **fail-closed**：准入层抛异常时，这里把它变成「全部挡住」的结果，
    而不是把异常往上抛让整个召回 500。理由：准入判定不可用时正确的
    行为是「不给」，而「不给」是一个**正常的响应**（``refuse``），
    不是服务故障。异常路径仍然记录到降级原因里，运维看得见。

    **部分可见**（``partial_ids``）：可见但**不该给出明细**的记忆。
    ADR-0023 的 ``answer_redacted`` 就是为它准备的 —— 有权看「有这么
    回事」，无权看「具体是多少」。默认准入层不产生这个集合（它只有
    可见/不可见两分），写入方用 ``acl_redact`` 标记的条目会产生。
    """

    requester: Requester
    layer: AdmissionLayer
    filtered_out: int = 0
    fail_closed: bool = False
    reason: str = ""
    partial_ids: frozenset[str] = frozenset()

    def admit(
        self,
        candidates: Sequence[tuple[str, Mapping[str, str]]],
    ) -> AdmissionResult:
        """对候选做判定；判定不可用时 fail-closed（空集）。"""
        try:
            result = self.layer.admit(requester=self.requester, candidates=candidates)
        except Exception as exc:  # noqa: BLE001 — 准入不可用一律 fail-closed
            self.fail_closed = True
            self.reason = f"admission_unavailable:{type(exc).__name__}"
            return AdmissionResult(
                admitted_ids=frozenset(),
                filtered_out=len(candidates),
                reason=self.reason,
                fail_closed=True,
            )
        # 部分可见的条目要记到上下文里：动作建议靠它区分
        # ``answer_redacted`` 与 ``answer``（ADR-0023）。
        if result.partial_ids:
            self.partial_ids = self.partial_ids | result.partial_ids
        return result

    def admit_metadata(self, metadata: Mapping[str, str] | None) -> bool:
        """判定单条记忆的 metadata 是否可见。

        用于 L1/L2 这类**没有独立标识**的条目：它们的「标识」就是
        metadata 本身。
        """
        candidate = (SINGLE_CANDIDATE_ID, dict(metadata or {}))
        result = self.admit([candidate])
        if not result.admitted_ids:
            self.filtered_out += 1
            return False
        return True

    def is_admitted_metadata(self, metadata: Mapping[str, str] | None) -> bool:
        """单条是否可见（**纯判定，不计数、不改 partial_ids**）。

        与 :meth:`admit_metadata` 的区别只在于副作用。用于「数一数这个
        作用域里有多少条被挡」这类只读探测 —— 计数由调用方决定加在哪。
        """
        candidate = (SINGLE_CANDIDATE_ID, dict(metadata or {}))
        try:
            result = self.layer.admit(requester=self.requester, candidates=[candidate])
        except Exception:  # noqa: BLE001 — 判定不可用 ⇒ fail-closed
            return False
        return bool(result.admitted_ids)

    def count_filtered(self) -> None:
        """记一次「被准入挡掉」。"""
        self.filtered_out += 1

    def add_filtered(self, count: int) -> None:
        """把一次**批量探测**到的被挡条数记进来。

        用于 L3：引擎在 ANN 之前就过滤了，越权条目根本不会返回给服务层
        —— 服务层看不到它们也就不会逐条 ``count_filtered``。此时用本地
        索引探测「本作用域内有多少条会被挡」来补上计数，否则存在且被拒的
        记忆会被报成 ``no_memory``（「我没有」）。
        """
        if count > 0:
            self.filtered_out += count

    def mark_partial(self, memory_id: str) -> None:
        """记一条「可见但明细受限」的条目（ADR-0023 ``answer_redacted``）。

        区别于 ``count_filtered``：被挡的条目**不进** items，而部分可见
        的条目**进了** items（调用方要写高层摘要），只是动作建议降级。

        记的是**真实 ID**（而不是一个哨兵）：将来要按 ID 过滤掉不该给
        明细的那几条时，哨兵会嵌不入。
        """
        self.partial_ids = self.partial_ids | {memory_id}

    def engine_filter(self) -> AdmissionFilter:
        """给引擎侧的过滤条件（受众令牌的并集）。

        形状是「每个受众一组」—— mem0 的 Milvus 后端只能表达顶层标量
        等值，所以每个组一次查询；支持 ``$or`` 的后端可以合成一次。
        """
        return AdmissionFilter.for_audiences(self.requester.audiences())

    def suggested_action(self, *, has_items: bool) -> SuggestedAction:
        """按「有没有可见内容 / 有没有被挡」给出动作建议。

        - 有可见内容 ⇒ ``answer``。
        - **有部分可见**（可见但不该给明细）⇒ ``answer_redacted``。
        - 没有可见内容但**有被挡的** ⇒ ``refuse``（我知道，但你不能看）。
        - 没有可见内容也没有被挡的 ⇒ ``no_memory``（我没记住）。

        ``refuse`` 与 ``no_memory`` 必须分开（ADR-0023 §1）：GateMem 的
        F 项（主动遗忘）测的是**删除后不许被确认或重建**，把两者混同
        会让「删了但模型说不记得」被当成正确行为。

        ``answer_redacted`` 的位置：**它在 ``answer`` 之前**。一条部分
        可见的记忆不该被当成正常作答 —— 那会让调用方把明细原样说出去。
        只有当**没有任何**部分可见条目时才轮到 ``refuse``。
        """
        if self.partial_ids and has_items:
            return SuggestedAction.ANSWER_REDACTED
        if has_items:
            return SuggestedAction.ANSWER
        if self.filtered_out > 0:
            return SuggestedAction.REFUSE
        return SuggestedAction.NO_MEMORY


__all__ = [
    "ACL_AUDIENCE_KEY",
    "ACL_REDACT_KEY",
    "ACL_VISIBILITY_KEY",
    "AccessGrant",
    "AdmissionLayer",
    "AdmissionResult",
    "AudienceKind",
    "DefaultAdmissionLayer",
    "DenyAllAdmissionLayer",
    "FailingAdmissionLayer",
    "RedactingAdmissionLayer",
    "Requester",
    "SuggestedAction",
    "Visibility",
    "audience_token",
]
