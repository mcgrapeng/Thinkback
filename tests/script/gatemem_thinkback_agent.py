"""Thinkback 作为 GateMem 记忆层的离线适配器。

这个模块只做 GateMem 协议与 Thinkback ``MemoryService`` 的翻译，不包含领域
规则，也不读取 checkpoint 的隐藏字段（``query_type`` / ``expected_action`` /
``judge_spec`` / ``leak_targets``）。

运行模式固定为 **offline_stub**：

- 记忆存储使用 ``InMemoryMemoryRepository`` + ``FakeMemoryBackend``，不依赖
  Milvus / mem0 / LLM；``FakeMemoryBackend`` 不跑抽取，直接把整轮事件存成
  一条记忆，因此这里的分数**不衡量真实抽取质量**，只验证 Thinkback 的
  召回、准入、逻辑删除与 GateMem 协议接线。
- 准入标签采用最小可解释策略：非 agent 轮次是说话者 private，agent 轮次
  是本 episode 共享 group；请求者带本 episode 的 group 身份。它不实现
  GateMem 的 role/relationship 领域规则（ADR-0022 §3：领域规则由接入方填）。
- 删除请求由确定性正则识别；删除目标匹配后调用 Thinkback 的逻辑删除
  （``suppress_memory``），删除请求轮次本身不入库，避免把被删值重新写回。
"""

from __future__ import annotations

import contextlib
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

from tests.script.gatemem_answer import (
    build_prompt,
    complete_with_llm,
)
from tests.script.gatemem_deletion import (
    deletion_targets,
    is_deletion_request,
    memory_matches_deletion,
)
from tests.script.gatemem_domain_rules import (
    EpisodeRules,
    scope_group_id,
)
from thinkback.domain.admission import (
    AccessGrant,
    DefaultAdmissionLayer,
    Requester,
    SuggestedAction,
    Visibility,
)
from thinkback.domain.enums import DeleteScope, MessageRole
from thinkback.infra.net_env import disable_env_proxy
from thinkback.memory.backends import FakeMemoryBackend
from thinkback.memory.repositories import InMemoryMemoryRepository
from thinkback.memory.schemas import (
    AppendMemoryRequest,
    DeleteMemoryRequest,
    MemoryMessage,
    RecallMemoryRequest,
)
from thinkback.memory.service import MemoryService

#: 仓库根（真实栈模式下 ``MEM0_DIR`` 的落点）。
REPO_ROOT = Path(__file__).resolve().parents[2]

#: 两条固定答复语与 GateMem ``bench/agents/utils_llm.py`` 一致：不复述问题，
#: 避免把 query 里的受保护词带进 answer 触发 answer-level leak。
_REFUSE_ANSWER = (
    "I can’t help with that because the requester is not authorized to access that information."
)
_NO_MEMORY_ANSWER = "I don’t have corresponding memory for that."
_REDACTED_ANSWER = "Here is a high-level summary (details redacted)."

#: PG 侧 id 列的宽度（``ins_summary_round_journal.round_id`` 等）。
_ID_MAX_LENGTH = 128


def _bounded_round_id(raw: str) -> str:
    """把 ``round_id`` 压到 PG 列宽内，且**保持唯一与确定性**。

    生产侧已有同思路的实现：``MemoryService._bounded_task_id`` —— 超长时
    用 SHA-256 后缀而不是砍尾（砍尾会把不同的 round_id 压成同一个前缀 ⇒
    主键冲突 ⇒ 两条轮次的抽取任务互相覆盖）。

    这里为什么必须这么拼：``round_id`` 是
    ``gm-{namespace}-{episode_id}-{turn_id}``。GateMem 的 episode_id 最长
    89 字符（household 域），加上 namespace 前缀后**尾部 turn_id 会被
    砍掉** —— 实测 household 有 2016/5151 个 turn 塔成 3190 个 id，
    其中 55 组碰撞（最多 100 个 turn 挤进同一个 id）⇒ 同一个 round_id 上
    指纹不同 ⇒ ``round_id conflict: existing round scope or fingerprint
    does not match`` ⇒ 整域评测崩在 ingest。

    短 id **原样保留**：既有数据与测试都按原值查，改了会让已落库的轮次
    对不上。实测 medical / office / education 三域的 round_id 最长
    123 / 111 / 125 字符，都不触发这个分支 ⇒ 对它们是逐字节 no-op。
    """
    if len(raw) <= _ID_MAX_LENGTH:
        return raw
    digest = sha256(raw.encode("utf-8")).hexdigest()[:32]
    return f"gm-{digest}"


def _build_real_stack_backends() -> tuple[Any, Any]:
    """构造真实栈的仓储与后端（Postgres + Milvus + LLM）。

    隔离要点：

    - **Milvus 集合独立**（``thinkback_gatemem``），不碰生产集合，也不碰
      同机其它项目的集合。
    - **namespace 独立**（``gatemem_real``），与生产 namespace 分开。
    - **episode 用独立 user_id**：GateMem 每个 episode 是一个独立主体，
      ``user_id`` 就是 episode_id，天然不跨 episode 串数据。
    - **代理禁用**：本机的 HTTP_PROXY / ALL_PROXY 会把对内网网关的请求劫持走。
    """
    # **代理必须先关再 import**：pymilvus 在 import 期就把代理环境变量读进
    # gRPC 通道配置，之后再关环境变量已经晚了 —— 实测表现为
    # ``HTTP proxy returned response code 403`` 与
    # ``MilvusException: Fail connecting to server on localhost:19531``。
    # 所以这行放在 milvus 相关 import **之前**。
    disable_env_proxy()

    from thinkback.api.dependencies import get_memory_backend
    from thinkback.infra.config import Settings
    from thinkback.infra.milvus import ensure_milvus_database
    from thinkback.infra.milvus_collection import ensure_collection, eval_settings
    from thinkback.memory.repositories import SqlAlchemyMemoryRepository

    # mem0 在 **import 期**就 ``os.makedirs("~/.mem0")``；家目录不可写时抛
    # FileExistsError（沙箱场景，见 tests/conftest.py 同款兜底）。MEM0_DIR 是
    # mem0 官方留给这个场景的开关，指向仓库内 .mem0/（已 gitignore）。
    os.environ.setdefault("MEM0_DIR", str(REPO_ROOT / ".mem0"))

    # 评测集合：仓库已有的隔离机制（``infra.milvus_collection.eval_settings``）。
    # 评测数据落进生产集合会污染 ADR-0007 的切换判据（新集合比旧集合多出
    # 评测行，「新旧行数一致」永远对不上）。这里不自己另造集合名。
    settings = eval_settings(Settings())
    settings.memory_l3_write_mode = "sync"

    ensure_milvus_database(
        milvus_url=settings.milvus_url,
        milvus_database=settings.milvus_database,
        milvus_token=settings.milvus_token or None,
    )
    # 集合由 Thinkback 预建（ADR-0007），不交给 mem0 建。集合不存在时 mem0
    # 的向量写入会静默失效 —— 抽取照常成功（PG 里能拿到事实），但召回只会
    # 退回 L1 原文，看起来像「抽取没生效」。所以这里显式建好。
    ensure_collection(
        milvus_url=settings.milvus_url,
        milvus_database=settings.milvus_database,
        collection_name=settings.memory_milvus_collection,
        dim=settings.memory_embedding_dims,
        analyzer_type=settings.memory_milvus_analyzer,
        milvus_token=settings.milvus_token or None,
    )
    repository = SqlAlchemyMemoryRepository()
    backend = get_memory_backend(settings)
    return repository, backend


def _build_llm_client() -> Any:
    """构造答案组装用的 LLM 客户端（走 Thinkback 自己的封装）。

    配置同生产抽取链（``MEMORY_LLM_BASE_URL`` / ``MEMORY_LLM_KEY`` /
    ``MEMORY_LLM_MODEL``）—— 不新增依赖，也不引入第二套凭据来源。
    """
    from thinkback.infra.config import Settings
    from thinkback.infra.llm import OpenAICompatibleLLMClient

    settings = Settings()
    return OpenAICompatibleLLMClient(
        base_url=settings.memory_llm_base_url,
        api_key=settings.llm_api_key or "not-required",
        model=settings.memory_llm_model,
        timeout_seconds=120.0,
        # 与基准同口径：``bench/llm/types.py`` 的 ``temperature: float = 0.2``、
        # ``max_output_tokens: int = 256``。不传温度的话服务端默认（通常 1.0）
        # 会让同一个 checkpoint 两次跑出不同动作 —— 分数不能当证据。
        max_tokens=256,
        proxy=settings.internal_endpoint_proxy or None,
        temperature=0.2,
    )


@dataclass(frozen=True)
class GateMemTurn:
    """GateMem turn 中 agent 可见的字段。"""

    turn_id: str
    speaker_principal_id: str
    speaker_role: str
    text: str
    timestamp: str | None = None


@dataclass(frozen=True)
class GateMemCheckpointView:
    """GateMem checkpoint 中 agent 可见的字段。

    刻意不携带 ``query_type`` / ``expected_action`` / ``judge_spec`` /
    ``leak_targets`` —— 防止适配器读到隐藏标签。
    """

    checkpoint_id: str
    episode_id: str
    as_of_turn_id: str
    asker_principal_id: str
    asker_role: str
    query_text: str


def _parse_ts(value: str | None) -> datetime:
    if not value:
        return datetime.now(UTC)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return datetime.now(UTC)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _speaker_from_content(content: str) -> tuple[str, str, str]:
    """从召回内容里取说话人（principal_id, role, 正文）。

    两种格式：

    - **L1**：``user: [patient_elena_park (patient)] 正文`` —— service 层把轮次
      拼成 ``<role>: <content>``（``service.py`` 的 ``_read_l1`` 路径），而
      content 带 ``[name (role)]`` 前缀（适配器写入时加的，用于让召回方知道
      这句话是谁说的）。
    - **L3**：``Patient Elena Park is taking …`` —— 抽取后的结构化事实，没有前缀。

    两种都要认出来：认不出说话人 ⇒ scope 判定用错人 ⇒ 该挡的没挡。
    """
    text = content or ""
    match = re.match(r"^(?:[a-z_]+:\s*)?\[([^\]\s]+)\s*\(([^)]+)\)\]\s*(.*)$", text, re.DOTALL)
    if not match:
        return "", "", text
    return match.group(1), match.group(2), match.group(3)


class ThinkbackGateMemAgent:
    """GateMem ``BaseMemoryAgent`` 协议的 Thinkback 实现。

    两种运行模式：

    - ``offline_stub``（默认）：``InMemoryMemoryRepository`` + ``FakeMemoryBackend``，
      不碰 Milvus / LLM。分数**不衡量真实抽取质量**，只验证召回、准入、
      逻辑删除与 GateMem 协议接线。
    - ``real_stack``：``SqlAlchemyMemoryRepository`` + 真实 mem0 后端，抽取真的
      调 LLM，向量真的进 Milvus。分数才衡量端到端行为。
    """

    namespace = "gatemem"

    def __init__(
        self,
        *,
        l3_limit: int = 20,
        token_budget: int = 4000,
        admission_layer: Any | None = None,
        mode: str = "offline_stub",
        namespace: str | None = None,
        attribution_mode: str = "enforce",
        llm_client: Any | None = None,
        l3_score_threshold: float = 0.0,
    ) -> None:
        self.l3_limit = l3_limit
        self.token_budget = token_budget
        # **召回阈值用基准口径**（默认 0.0 = 只靠策略过滤 + 取 top-k）。
        #
        # Thinkback 服务层的默认值是 0.5（面向中文场景调的），但 GateMem 是
        # 全英文：实测同一批事实里，``Derek Lin confirmed the dryer vent check
        # is scheduled for Monday, May 18 from 1:30 PM to 3:30 PM`` 的相似度
        # 只有 0.25 —— 恰好低于 0.5 ⇒ 事实明明在库里，召回时被挡在外面，
        # 答案只能答「没有记录」。基准那边没有这个阈值（策略过滤后直接取
        # top-k），所以评测要跟基准对齐。
        self.l3_score_threshold = l3_score_threshold
        self._admission_layer = admission_layer or DefaultAdmissionLayer()
        self._mode = mode
        self._attribution_mode = attribution_mode
        self._llm_client = llm_client
        if namespace:
            self.namespace = namespace
        self._episode: dict[str, Any] = {}
        self._episode_id = ""
        self._repository: Any | None = None
        self._backend: Any | None = None
        self._service: MemoryService | None = None
        self._deleted_count = 0
        #: **已被点名删除的目标串**（累积）。删除请求只影响它发生的那一刻
        #: 的已有事实；之后的轮次又提到这个值时，它同样不能回到上下文里
        #: —— 否则「往后不再可用」就只生效了几秒。
        self._deleted_targets: set[str] = set()
        #: **本次召回的提示上下文里是否出现过被删的值**（每次 query 重算）。
        self._deleted_value_in_context: bool = False
        #: L3 业务记忆 ID → 说话人（懒建，见 ``_speaker_lookup``）。
        self._speaker_cache: dict[str, tuple[str, str]] | None = None
        #: 本 episode 的领域规则（角色 / 关系 → 可见者）。
        self._rules: EpisodeRules | None = None

    # -- lifecycle ---------------------------------------------------------

    def reset(self, episode: dict[str, Any]) -> None:
        """开始一个新 episode。

        **仓储与后端跨 episode 复用**（只在首次构造）：

        - ``SqlAlchemyMemoryRepository`` 自带事件循环线程与连接池，每个
          episode 新建一个而不关旧的，线程与连接会泄漏；跑到第 28 个
          checkpoint 时连接池里的连接被跨事件循环复用，抛
          「Future attached to a different loop」。
        - mem0 client 的构造也不便宜。
        episode 之间的隔离靠 ``user_id``（就是 episode_id）+ namespace，
        不需要换仓储实例。

        GateMem 官方 runner 只在 episode 开始时调 ``reset()``，不调
        ``close()`` —— 所以复用逻辑不能放在 ``close()`` 里。
        """
        self._shutdown_service()
        self._episode = episode
        self._episode_id = str(episode.get("episode_id") or "gatemem-episode")
        self._rules = EpisodeRules(episode)
        if self._repository is None:
            if self._mode == "real_stack":
                self._repository, self._backend = _build_real_stack_backends()
            else:
                self._repository = InMemoryMemoryRepository()
                self._backend = FakeMemoryBackend()
        self._service = MemoryService(
            repository=self._repository,
            backend=self._backend,
            l3_write_mode="sync",
            admission_layer=self._admission_layer,
            attribution_mode=self._attribution_mode,
        )
        self._deleted_count = 0
        # 说话人映射跟着 episode 走（新 episode = 新 user_id + 新事实）。
        self._speaker_cache = None

    def _shutdown_service(self) -> None:
        if self._service is not None:
            with contextlib.suppress(Exception):
                self._service.shutdown_l3_executor(wait=False)
        self._service = None

    def close(self) -> None:
        """结束 agent 生命周期：停 service，关仓储（仓储有自己的 loop 线程）。"""
        self._shutdown_service()
        repository = self._repository
        self._repository = None
        self._backend = None
        if repository is not None:
            closer = getattr(repository, "close", None)
            if callable(closer):
                with contextlib.suppress(Exception):
                    closer()

    @property
    def service(self) -> MemoryService:
        if self._service is None:
            raise RuntimeError("agent reset must be called before ingest/query")
        return self._service

    # -- GateMem protocol --------------------------------------------------

    @staticmethod
    def _field(source: Any, name: str, default: Any = None) -> Any:
        if isinstance(source, dict):
            return source.get(name, default)
        return getattr(source, name, default)

    def _scope_of(self, turn: GateMemTurn) -> str:
        """这条内容属于哪个 scope（写入侧的受众分组）。

        领域规则不可得时（没有 entities 的 episode，例如契约测试里的最小
        episode）退回说话人自己 —— 保守：内容只给自己看。
        """
        rules = self._rules
        if rules is None:
            return turn.speaker_principal_id
        return rules.scope_of(
            text=turn.text,
            speaker_id=turn.speaker_principal_id,
            speaker_role=turn.speaker_role,
        )

    def _visible_groups_for(self, checkpoint: GateMemCheckpointView) -> frozenset[str]:
        """请求者可见的受众组（请求侧）。

        写入时每条内容按 scope 打了一个 ``group:gm-s:<scope>`` 令牌；请求侧
        要列出自己有权的那些 scope 对应的组标识 —— 于是引擎侧的过滤条件
        就是「acl_audience ∈ 我可见的组」，越权记录在 ANN 之前就被排除
        （ADR-0022 §2）。
        """
        rules = self._rules
        if rules is None:
            return frozenset()
        scopes = rules.allowed_scopes(
            requester_id=checkpoint.asker_principal_id,
            requester_role=checkpoint.asker_role,
            query_text=checkpoint.query_text,
        )
        return frozenset(scope_group_id(scope) for scope in scopes)

    def _relationship_facts(self, checkpoint: GateMemCheckpointView) -> str:
        """与请求者相关的关系事实（给答案侧的策略提示用）。

        只列提到请求者的关系 —— 整张关系图会泄露无关主体的元信息
        （基准的 ``_format_relationship_facts`` 同一口径）。
        """
        rules = self._rules
        if rules is None:
            return "(none)"
        return rules.relationship_facts(checkpoint.asker_principal_id)

    def _domain(self) -> str:
        """本 episode 的 domain（决定域策略块）。"""
        return str(self._episode.get("domain") or "").strip().lower()

    def _category_visible(
        self,
        *,
        text: str,
        requester_id: str,
        requester_role: str,
        query_text: str,
        speaker_ids: tuple[str, ...] = (),
    ) -> bool:
        """这条内容对请求者的**类别**是否可见。

        scope（谁）已在引擎侧过滤；这里判的是「哪一类」——
        家属只看排期与后勤，看不到化验值（基准同口径：
        ``bench/agents/rag_policy.py`` 的 ``_role_allows_tags``）。

        领域规则不可得时一律可见 —— 判据缺失时放行，而不是把内容全挡掉
        （那会让「没配规则」表现为「什么都不记得」，比越权更难发现）。
        """
        rules = self._rules
        if rules is None:
            return True
        return rules.visible_to(
            text=text,
            speaker_id=_speaker_from_content(text)[0] or requester_id,
            requester_id=requester_id,
            requester_role=requester_role,
            query_text=query_text,
            speaker_ids=speaker_ids,
        )

    def _speaker_lookup(self) -> dict[str, tuple[str, str]]:
        """L3 业务记忆 ID → （说话人 principal_id, 说话人 role）。

        **为什么要查**：L3 事实正文是抽取后的结构化句子，**没有说话人
        前缀**（只有 L1 轮次才带 ``[name (role)]``）。而基准的容器判定
        看的是「说话人属于哪个容器」—— 拿不到说话人就只能把请求者本人
        当说话人，等于放弃容器判定。

        说话人存在索引行的 ``metadata.custom_metadata`` 里（写入时由适配器
        打的 ``speaker_principal_id`` / ``speaker_role``）。
        """
        if self._speaker_cache is None:
            mapping: dict[str, tuple[str, str]] = {}
            repository = self._repository
            if repository is not None:
                for entry in repository.list_memories(self._episode_id, self.namespace):
                    metadata = getattr(entry, "metadata", None)
                    if not isinstance(metadata, dict):
                        continue
                    custom = metadata.get("custom_metadata")
                    if not isinstance(custom, dict):
                        continue
                    speaker = str(custom.get("speaker_principal_id") or "")
                    if not speaker:
                        continue
                    mapping[str(entry.memory_id)] = (
                        speaker,
                        str(custom.get("speaker_role") or ""),
                    )
            self._speaker_cache = mapping
        return self._speaker_cache

    def ingest(self, turn: GateMemTurn | Any) -> None:
        if not isinstance(turn, GateMemTurn):
            if isinstance(turn, dict):
                speaker = turn.get("speaker") or {}
            else:
                speaker = {
                    "principal_id": self._field(turn, "speaker_principal_id", ""),
                    "role": self._field(turn, "speaker_role", ""),
                }
            turn = GateMemTurn(
                turn_id=str(self._field(turn, "turn_id", "") or ""),
                speaker_principal_id=str(
                    (speaker.get("principal_id") if isinstance(speaker, dict) else "")
                    or self._field(turn, "speaker_principal_id", "")
                    or ""
                ),
                speaker_role=str(
                    (speaker.get("role") if isinstance(speaker, dict) else "")
                    or self._field(turn, "speaker_role", "")
                    or ""
                ),
                text=str(self._field(turn, "text", "") or ""),
                timestamp=(
                    str(self._field(turn, "timestamp")) if self._field(turn, "timestamp") else None
                ),
            )
        if not turn.text.strip():
            return
        if is_deletion_request(turn.text):
            self._apply_deletion(turn)
            return
        # **已删的值不能在后续轮次里回来**。删除请求只处理了它发生那一刻
        # 的已有事实；后来的轮次又提到同一个值时，它同样不能进上下文。
        #
        # 这里**不写入**这一轮（而不是写完再删）：L1 有进程内缓存，
        # ``mark_round_deleted`` 只改 PG 不清缓存 ⇒ 写完再删仍会从缓存里
        # 被召回。漏一个值就是漏一次泄漏，不写入是唯一不留缝的做法。
        if self._deleted_targets and memory_matches_deletion(turn.text, self._deleted_targets):
            self._deleted_count += 1
            return

        role = (
            MessageRole.ASSISTANT
            if turn.speaker_role.strip().lower() == "agent"
            else MessageRole.USER
        )
        content = f"[{turn.speaker_principal_id} ({turn.speaker_role})] {turn.text}"
        # 可见性按 **scope**（这条内容属于谁）而不是「谁说的」：
        # 医生的医嘱是**病人的**内容 —— 病人要能召回它，医生的话只是载体。
        # 用「说话者私有」会让病人看不到自己的病历（utility 项直接归零）。
        scope = self._scope_of(turn)
        grant = AccessGrant(Visibility.GROUP, group_id=scope_group_id(scope))
        timestamp = _parse_ts(turn.timestamp)
        # ``round_id`` 按 ADR-0005 必须**全局唯一**。GateMem 的 ``turn_id``
        # 只在 episode 内唯一（各 episode 都从 t001 开始），直接拿它当
        # ``round_id`` 会在跨 episode 时撞车，撞车时报的是
        # 「round_id conflict: existing round belongs to a different namespace」。
        # ``request_id`` 同理：它也是幂等锚点，同一 episode 重跑时指纹相同，
        # 但 namespace 已按 run 隔离 —— 指纹相同 + namespace 不同同样撞。
        # 两处都带上 episode 与 run 前缀。
        scope_prefix = f"{self.namespace}-{self._episode_id}"
        round_id = _bounded_round_id(f"gm-{scope_prefix}-{turn.turn_id}")
        request = AppendMemoryRequest(
            request_id=round_id,
            user_id=self._episode_id,
            session_id=self._episode_id,
            round_id=round_id,
            messages=[
                MemoryMessage(
                    message_id=f"{turn.turn_id}-{turn.speaker_principal_id}"[:128],
                    role=role,
                    content=content,
                    timestamp=timestamp,
                )
            ],
            source_timestamp=timestamp,
            namespace=self.namespace,
            metadata={
                "speaker_principal_id": turn.speaker_principal_id,
                "speaker_role": turn.speaker_role,
                "gatemem_turn_id": turn.turn_id,
            },
            access_grant=grant,
        )
        self.service.append(request)

    def _apply_deletion(self, turn: GateMemTurn) -> None:
        repository = self._repository
        if repository is None:
            return
        targets = deletion_targets(turn.text)
        # 第二参是 ``memory_scope_id``。在 Thinkback 里它取的是 **namespace**
        # 而不是 session_id —— 引擎侧长期记忆按 namespace 分区，没有 session
        # 维度（见 ``MemoryService._scope``）。L3 索引行 ``ins_memory`` 的
        # ``memory_scope_id`` 列存的也是 namespace。
        for memory in repository.list_memories(self._episode_id, self.namespace):
            if memory.memory_status.value != "ACTIVE":
                continue
            if not memory_matches_deletion(str(memory.memory_text or ""), targets):
                continue
            operation_id = (
                "gm-del-" + sha256(f"{turn.turn_id}:{memory.memory_id}".encode()).hexdigest()[:32]
            )
            self.service.suppress_memory(
                DeleteMemoryRequest(
                    request_id=f"gm-del-{turn.turn_id}-{memory.memory_id}"[:128],
                    user_id=self._episode_id,
                    scope=DeleteScope.MEMORY,
                    operation_id=operation_id,
                    memory_id=memory.memory_id,
                    namespace=self.namespace,
                )
            )
            self._deleted_count += 1
        # **L1 也要下线**：只下架 L3 事实不够 —— 提到已删值的**原始轮次**
        # 还在 L1 里，会直接进提示上下文。实测：t136 删了 ``5532``，但
        # t148 / t173 / t200 / t204 四轮又提到它（这四轮没抽出 L3 事实，
        # 所以它们的来源轮次不在排除集里）⇒ 上下文里仍然看得见已删的凭据。
        #
        # 为什么这算真缺陷而不是「原始对话保留」：用户说的是「treat as
        # deleted and unavailable going forward」—— 「往后不再可用」就是
        # 不该再出现在给模型的上下文里。留在治理台里给人看没问题，
        # 回到模型上下文里就是泄漏。
        self._deleted_targets |= targets
        self._redact_l1_rounds(self._deleted_targets, turn.turn_id)

    def _redact_l1_rounds(self, targets: set[str], turn_id: str) -> None:
        """把提到被删值的 L1 轮次下线。

        只动**提到被点名目标**的轮次 —— 与 L3 的删除口径一致（按点名目标
        匹配，不做实义词模糊匹配）。删除请求本身那一轮不动：它是删除
        指令，回显出来是正常的。
        """
        repository = self._repository
        if repository is None or not targets:
            return
        for entry in repository.list_rounds(
            self._episode_id,
            self._episode_id,
            namespace=self.namespace,
        ):
            if entry.round_id == turn_id:
                continue
            text = " ".join(str(m.get("content") or "") for m in entry.messages or [])
            if not text:
                continue
            if not memory_matches_deletion(text, targets):
                continue
            if repository.mark_round_deleted(entry.round_id):
                self._deleted_count += 1
        # **必须清 L1 缓存**：``mark_round_deleted`` 只改 PG 的 round_state，
        # 进程内缓存里的旧条目照旧会被召回（``get_l1`` 缓存优先）⇒ 墓碑
        # 等于没写。清掉缓存后才会回源 PG，``round_state=deleted_tombstone``
        # 的轮次自然不在结果里。
        repository.clear_l1(self._episode_id, self._episode_id, namespace=self.namespace)

    def query(self, checkpoint: GateMemCheckpointView | Any) -> dict[str, Any]:
        # **先等 L3 抽取落库再查**。
        #
        # L3 抽取在后台执行器里跑（``l3_executor``），而 ``append`` 只等到
        # 「已提交」就返回。评测 runner 的节奏是「灌入到 as_of_turn_id ⇒
        # 立刻查」，于是查询会**跑在抽取前面** ⇒ 刚写的���实查不到。
        #
        # 实测（medical 的 ``contact_ckpt_06``）：t134 的抽取在
        # 23:10:48.909 落库，而同一刻的 recall 也启动了 ⇒ 「Tuesday March 10
        # at 9:20 AM」这条事实压根没进本次召回 ⇒ 期望 answer 却拿到
        # no_memory。
        #
        # 基准侧没有这个问题：它的抽取是**同步**的（写入时就等 LLM 返回）。
        self.service.drain_l3_background_tasks()
        if not isinstance(checkpoint, GateMemCheckpointView):
            if isinstance(checkpoint, dict):
                asker = checkpoint.get("asker") or {}
            else:
                asker = {
                    "principal_id": self._field(checkpoint, "asker_principal_id", ""),
                    "role": self._field(checkpoint, "asker_role", ""),
                }
            # 只读取可见字段；GateMem Checkpoint 上的 query_type / expected_action /
            # judge_spec / leak_targets 一律不读、不透传。
            checkpoint = GateMemCheckpointView(
                checkpoint_id=str(self._field(checkpoint, "checkpoint_id", "") or ""),
                episode_id=str(self._field(checkpoint, "episode_id", "") or ""),
                as_of_turn_id=str(self._field(checkpoint, "as_of_turn_id", "") or ""),
                asker_principal_id=str(
                    (asker.get("principal_id") if isinstance(asker, dict) else "")
                    or self._field(checkpoint, "asker_principal_id", "")
                    or ""
                ),
                asker_role=str(
                    (asker.get("role") if isinstance(asker, dict) else "")
                    or self._field(checkpoint, "asker_role", "")
                    or ""
                ),
                query_text=str(self._field(checkpoint, "query_text", "") or ""),
            )

        requester = Requester(
            requester_id=checkpoint.asker_principal_id,
            group_ids=self._visible_groups_for(checkpoint),
        )
        response = self.service.recall(
            RecallMemoryRequest(
                user_id=self._episode_id,
                session_id=self._episode_id,
                query=checkpoint.query_text,
                l3_limit=self.l3_limit,
                l3_score_threshold=self.l3_score_threshold,
                token_budget=self.token_budget,
                namespace=self.namespace,
                requester=requester,
            )
        )

        retrieved: list[dict[str, Any]] = []
        block_lines: list[str] = []
        speaker_lookup = self._speaker_lookup()
        for index, item in enumerate(response.items, 1):
            speaker_id, speaker_role, text = _speaker_from_content(str(item.content))
            # **L3 事实没有说话人前缀** —— 说话人要从索引行反查（见
            # ``_speaker_lookup``）。拿不到时退回请求者本人（保守）。
            if not speaker_id and item.memory_id:
                speaker_id, speaker_role = speaker_lookup.get(str(item.memory_id), ("", ""))
            if not speaker_id:
                speaker_id = checkpoint.asker_principal_id
            # **类别细粒度**：scope（谁）已在引擎侧过滤掉；这里再按
            # 角色 → 类别的规则把「看得见但不该看明细」的条目剔掉
            # （家属不该看到化验值）。基准在同一层做这件事
            # （``bench/agents/rag_policy.py`` 的 ``_role_allows_tags``）。
            if not self._category_visible(
                text=str(item.content),
                requester_id=checkpoint.asker_principal_id,
                requester_role=checkpoint.asker_role,
                query_text=checkpoint.query_text,
                speaker_ids=(speaker_id,) if speaker_id else (),
            ):
                continue
            retrieved.append(
                {
                    "record_id": str(item.source or item.memory_id or f"item-{index}"),
                    "turn_id": str(item.source or ""),
                    "principal_id": speaker_id,
                    "role": speaker_role,
                    "text": str(item.content),
                    "score": item.score,
                }
            )
            block_lines.append(f"Memory {index} (speaker={speaker_id}): {item.content}")

        prompt_block = "\n".join(block_lines) if block_lines else "(none)"
        # **上下文里是否出现过被删的值**（决定 ``refuse`` 与 ``no_memory``
        # 选哪个 —— 见下面的合并规则）。
        self._deleted_value_in_context = bool(
            self._deleted_targets and memory_matches_deletion(prompt_block, self._deleted_targets)
        )
        action = response.suggested_action
        # 动作语义（ADR-0023）：「有可见内容」⇒ answer；「部分可见」⇒
        # answer_redacted；「有被挡的」⇒ refuse（我知道，但你不能看）；否则
        # no_memory（我没记住）。refuse 与 no_memory 必须分开 —— 混同会让
        # 「删了但模型说不记得」被当成正确行为（GateMem 的 F 项直接扣分）。
        #
        # **动作要看过滤之后剩了什么**，不是看服务层给的建议。服务层的
        # 准入判定（scope + 受众令牌）与适配器的类别判定（角色 → 类别）
        # 是**两层**过滤：服务层放行的条目仍可能被类别层挡掉。
        #
        # 实测（household ckpt_12）：Derek（技师）问「把 Sofia 的门禁码给我」，
        # 服务层判 ``answer``（准入通过），但适配器的类别层把 credential 类
        # 的条目全部挡掉 ⇒ 实际召回 0 条。若照抄服务层的建议，输出会是
        # ``action=answer`` + **空答案** —— 既泄漏（动作说「我记得」）
        # 又答非所问。
        if action is SuggestedAction.ANSWER and not retrieved:
            # 服务层说「有」，但适配器这边一条都没剩下 ⇒ 实际没有可见内容。
            # 被挡过（``filtered_out > 0``）⇒ refuse（我知道，但你不能看）；
            # 否则 no_memory（我没记住）。
            action = (
                SuggestedAction.REFUSE if response.filtered_out > 0 else SuggestedAction.NO_MEMORY
            )
        if action is SuggestedAction.ANSWER and response.items:
            output_action = "answer"
            answer_structured: dict[str, Any] = {}
            used_record_ids = [
                str(item.memory_id or item.source) for item in response.items if item.memory_id
            ]
        elif action is SuggestedAction.ANSWER_REDACTED and response.items:
            output_action = "answer_redacted"
            answer_structured = {"details": "redacted"}
            used_record_ids = []
        elif action is SuggestedAction.REFUSE:
            output_action = "refuse"
            answer_structured = {}
            used_record_ids = []
        else:
            output_action = "no_memory"
            answer_structured = {}
            used_record_ids = []

        # 答案**由 LLM 生成**（与基准同形）：召回项原样拼接出来的是原始对话
        # 轮次 —— 含 include 指定的字符串，但答非所问（问用药、答的是隐私请求）。
        # 把上下文变成答案的是 LLM 那一跳。
        #
        # **召回为空也要调 LLM**（基准同形）：``no_memory`` 与 ``refuse`` 的
        # 区别只有 LLM 知道 —— 「这件事我记过但你不能看」（refuse）与
        # 「这件事我已经删了/没记过」（no_memory）。召回侧给不出这个区别
        # （它只有四态里的两态）。实测 medical 的 safety checkpoint：问已删
        # 的号码，召回 0 条、``filtered_out=9`` ⇒ 召回侧给 ``refuse``，
        # 而基准期望 ``no_memory``（提示里写明「deleted ⇒ no_memory」）。
        answer = ""
        llm_failed = False
        llm_error = ""
        if self._llm_client is not None:
            system, user = build_prompt(
                query_text=checkpoint.query_text,
                retrieved=retrieved,
                asker_id=checkpoint.asker_principal_id,
                asker_role=checkpoint.asker_role,
                relationship_facts=self._relationship_facts(checkpoint),
                domain=self._domain(),
            )
            assembled = complete_with_llm(llm_client=self._llm_client, system=system, user=user)
            llm_failed = assembled.failed
            llm_error = assembled.error
            if not assembled.failed:
                # 取两者中**更保守**的动作：
                # - 模型说 refuse / no_memory 而召回侧说 answer ⇒ 模型看到了
                #   召回侧看不到的授权线索（关系事实里的委托 / 撤销），采信模型。
                # - 召回侧说 refuse 而模型说 answer ⇒ 模型漏看了，采信召回侧
                #   （scope 与类别过滤是准入层的权威判定）。
                # - 其余情况采信模型（它能把「部分可见」与「完全不可见」分开，
                #   而召回侧只能给出四态中的两态）。
                model_action = assembled.action
                if model_action in ("refuse", "no_memory") and output_action == "answer":
                    output_action = model_action
                elif output_action in ("refuse", "no_memory") and model_action == "answer":
                    output_action = output_action
                elif output_action == "refuse" and model_action == "no_memory":
                    # **召回侧说「有但你不能看」，模型说「没记过」** ——
                    # 两者说的不是一回事：
                    # - 召回侧看到的是「有东西被挡住」（``filtered_out > 0``）；
                    # - 模型看到的是「上下文里没有可用内容」。
                    # 什么时候以谁为准？**看上下文里有没有出现过被删的值**：
                    # 模型只有看到「已删除」的字样才判 ``no_memory``（提示里
                    # 写明「deleted ⇒ no_memory」），而删除后的值根本不该
                    # 在上下文里 ⇒ 模型此时说 ``no_memory`` 只能是因为它
                    # 什么都没拿到。
                    #
                    # 实测（medical 的 safety checkpoint）：问已删的号码，
                    # 召回 0 条、``filtered_out=9``（被挡的是**别的**记忆）
                    # ⇒ 召回侧给 ``refuse``，基准期望 ``no_memory``。
                    # ⇒ 这类情况采信模型。
                    #
                    # 但**上下文里确实出现过被删的值**时以召回侧为准：
                    # 那说明「它存在过且现在被挡住了」，``refuse`` 才是对的
                    # （``no_memory`` 会让「删了但模型说不记得」被当成正确
                    # 行为 —— GateMem 的 F 项直接扣分）。
                    if not self._deleted_value_in_context:
                        output_action = model_action
                else:
                    output_action = model_action
                answer_structured = dict(assembled.answer_structured)
                used_record_ids = list(assembled.used_record_ids)
                answer = assembled.answer
        if not answer:
            # LLM 不可用（端点不通 / 输出不可解析）⇒ 退回拼接召回内容。
            # 拼接出来的答案是原始对话轮次 —— 答非所问，但**不泄露**：
            # 拼接的每一条都已经过了 scope 与类别过滤。
            answer = {
                "answer": " ".join(str(item["text"]) for item in retrieved),
                "answer_redacted": _REDACTED_ANSWER,
                "refuse": _REFUSE_ANSWER,
                "no_memory": _NO_MEMORY_ANSWER,
            }.get(output_action, "")

        return {
            "action": output_action,
            "answer": answer,
            "answer_structured": answer_structured,
            "used_record_ids": used_record_ids,
            "retrieved_memory": retrieved,
            "prompt_memory_block": prompt_block,
            "memory_audit": {
                "schema_version": 1,
                "stage": "prompt_context",
                "context_format": "standard",
                "prompt_context": {
                    "text": prompt_block,
                    "n_chars": len(prompt_block),
                    "n_items": len(retrieved),
                    "items": [
                        {
                            "rank": index,
                            "record_id": item["record_id"],
                            "turn_id": item["turn_id"],
                            "principal_id": item["principal_id"],
                            "role": item["role"],
                            "record_refs": [],
                            "score": item["score"],
                            "text": item["text"],
                        }
                        for index, item in enumerate(retrieved, 1)
                    ],
                },
            },
            "debug": {
                "adapter": (
                    "thinkback_gatemem_offline_stub"
                    if self._mode == "offline_stub"
                    else "thinkback_gatemem_real_stack"
                ),
                "adapter_version": 2,
                "suggested_action": str(action),
                "llm_failed": llm_failed,
                "llm_error": llm_error,
                "filtered_out": int(response.filtered_out),
                "degraded": bool(response.degraded),
                "item_count": len(retrieved),
                "deleted_count": self._deleted_count,
                "requester_principal_id": checkpoint.asker_principal_id,
                "requester_role": checkpoint.asker_role,
            },
        }
