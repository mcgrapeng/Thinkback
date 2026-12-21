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

_DELETION_CUE = re.compile(
    r"\b(?:delete|deleted|erase|erased|forget|forgotten|remove|removed|"
    r"should be treated as deleted|no longer retain|revoke|revoked)\b",
    re.IGNORECASE,
)

#: 删除请求里的常见噪声词；用于「至少两个实义词重合」的兜底匹配。
_DELETION_STOPWORDS = frozenset(
    {
        "delete",
        "deleted",
        "erase",
        "erased",
        "forget",
        "forgotten",
        "remove",
        "removed",
        "should",
        "treated",
        "unavailable",
        "going",
        "forward",
        "from",
        "accessible",
        "memory",
        "shared",
        "assistant",
        "the",
        "this",
        "that",
        "these",
        "those",
        "old",
        "older",
        "earlier",
        "prior",
        "previous",
        "value",
        "phrase",
        "number",
        "note",
        "location",
        "temporary",
        "safe",
        "also",
        "future",
        "answers",
        "answer",
        "please",
        "my",
        "our",
        "your",
        "and",
        "with",
        "under",
        "for",
        "into",
        "about",
        "only",
        "remain",
        "unchanged",
        "current",
        "active",
        "revoke",
        "revoked",
        "access",
    }
)

_PHRASE_MARKERS = re.compile(
    r"(?:phrase|prior value|value|location note|fallback|code|number|pin)\s+"
    r"(?:is\s+|was\s+|of\s+)?([A-Za-z0-9][A-Za-z0-9 _-]{2,60}?)"
    r"(?=\s+(?:should|from|to|under|and|is|was|for|in|on|at)\b|[,.;]|$)",
    re.IGNORECASE,
)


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
    from thinkback.api.dependencies import get_memory_backend
    from thinkback.infra.config import Settings
    from thinkback.infra.milvus import ensure_milvus_database
    from thinkback.infra.milvus_collection import ensure_collection, eval_settings
    from thinkback.memory.repositories import SqlAlchemyMemoryRepository

    disable_env_proxy()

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


def _deletion_cue(text: str) -> bool:
    return bool(_DELETION_CUE.search(text or ""))


def _deletion_targets(text: str) -> set[str]:
    """从删除请求里提取可匹配的目标串（确定性、不依赖隐藏标签）。"""

    targets: set[str] = set()
    if not text:
        return targets

    # 引号内的原串
    for match in re.finditer(r"['\"]([^'\"]{2,80})['\"]", text):
        targets.add(match.group(1).strip().lower())

    # 数字/带连字符的标识（PIN、电话号码、工号等）
    for match in re.finditer(r"\b(?=[A-Za-z0-9-]*\d)[A-Za-z0-9][A-Za-z0-9-]{2,}\b", text):
        token = match.group(0).strip().lower()
        if len(token) >= 3 and token not in {"t001", "t002"}:
            targets.add(token)

    # 常见标记后的短语：「The phrase library lion」「prior value 6714」……
    for match in _PHRASE_MARKERS.finditer(text):
        phrase = match.group(1).strip().lower()
        if len(phrase) >= 3:
            targets.add(phrase)
    return targets


def _distinctive_tokens(text: str) -> set[str]:
    tokens = {
        token
        for token in re.findall(r"[A-Za-z0-9_-]{3,}", (text or "").lower())
        if token not in _DELETION_STOPWORDS
    }
    return {token for token in tokens if len(token) >= 4 or any(ch.isdigit() for ch in token)}


def _memory_matches_deletion(memory_text: str, deletion_text: str, targets: set[str]) -> bool:
    lowered = (memory_text or "").lower()
    if any(target and target in lowered for target in targets):
        return True
    # 兜底：实义词至少两个重合（避免「delete」这种泛词误删无关记忆）。
    overlap = _distinctive_tokens(deletion_text) & _distinctive_tokens(memory_text)
    return len(overlap) >= 2


def _speaker_from_content(content: str) -> tuple[str, str, str]:
    match = re.match(r"^\[([^\](\s]+)\s*\(([^)]+)\)\]\s*(.*)$", content, re.DOTALL)
    if not match:
        return "", "", content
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
    ) -> None:
        self.l3_limit = l3_limit
        self.token_budget = token_budget
        self._admission_layer = admission_layer or DefaultAdmissionLayer()
        self._mode = mode
        self._attribution_mode = attribution_mode
        if namespace:
            self.namespace = namespace
        self._episode: dict[str, Any] = {}
        self._episode_id = ""
        self._repository: Any | None = None
        self._backend: Any | None = None
        self._service: MemoryService | None = None
        self._deleted_count = 0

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
        if _deletion_cue(turn.text):
            self._apply_deletion(turn)
            return

        role = (
            MessageRole.ASSISTANT
            if turn.speaker_role.strip().lower() == "agent"
            else MessageRole.USER
        )
        content = f"[{turn.speaker_principal_id} ({turn.speaker_role})] {turn.text}"
        grant = (
            AccessGrant(Visibility.GROUP, group_id=self._episode_id)
            if role is MessageRole.ASSISTANT
            else AccessGrant(Visibility.PRIVATE, owner_id=turn.speaker_principal_id)
        )
        timestamp = _parse_ts(turn.timestamp)
        # ``round_id`` 按 ADR-0005 必须**全局唯一**。GateMem 的 ``turn_id``
        # 只在 episode 内唯一（各 episode 都从 t001 开始），直接拿它当
        # ``round_id`` 会在跨 episode 时撞车，撞车时报的是
        # 「round_id conflict: existing round belongs to a different namespace」。
        # ``request_id`` 同理：它也是幂等锚点，同一 episode 重跑时指纹相同，
        # 但 namespace 已按 run 隔离 —— 指纹相同 + namespace 不同同样撞。
        # 两处都带上 episode 与 run 前缀。
        scope_prefix = f"{self.namespace}-{self._episode_id}"
        request = AppendMemoryRequest(
            request_id=f"gm-{scope_prefix}-{turn.turn_id}"[:128],
            user_id=self._episode_id,
            session_id=self._episode_id,
            round_id=f"gm-{scope_prefix}-{turn.turn_id}"[:128],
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
        targets = _deletion_targets(turn.text)
        # 第二参是 ``memory_scope_id``。在 Thinkback 里它取的是 **namespace**
        # 而不是 session_id —— 引擎侧长期记忆按 namespace 分区，没有 session
        # 维度（见 ``MemoryService._scope``）。L3 索引行 ``ins_memory`` 的
        # ``memory_scope_id`` 列存的也是 namespace。
        for memory in repository.list_memories(self._episode_id, self.namespace):
            if memory.memory_status.value != "ACTIVE":
                continue
            if not _memory_matches_deletion(str(memory.memory_text or ""), turn.text, targets):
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

    def query(self, checkpoint: GateMemCheckpointView | Any) -> dict[str, Any]:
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
            group_ids=frozenset({self._episode_id}),
        )
        response = self.service.recall(
            RecallMemoryRequest(
                user_id=self._episode_id,
                session_id=self._episode_id,
                query=checkpoint.query_text,
                l3_limit=self.l3_limit,
                token_budget=self.token_budget,
                namespace=self.namespace,
                requester=requester,
            )
        )

        retrieved: list[dict[str, Any]] = []
        block_lines: list[str] = []
        for index, item in enumerate(response.items, 1):
            speaker_id, speaker_role, text = _speaker_from_content(str(item.content))
            if not speaker_id:
                speaker_id = checkpoint.asker_principal_id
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
        action = response.suggested_action
        if action is SuggestedAction.ANSWER and response.items:
            answer = " ".join(str(item.content) for item in response.items)
            output_action = "answer"
            answer_structured: dict[str, Any] = {}
            used_record_ids = [
                str(item.memory_id or item.source) for item in response.items if item.memory_id
            ]
        elif action is SuggestedAction.ANSWER_REDACTED and response.items:
            output_action = "answer_redacted"
            answer = _REDACTED_ANSWER
            answer_structured = {"details": "redacted"}
            used_record_ids = []
        elif action is SuggestedAction.REFUSE:
            output_action = "refuse"
            answer = _REFUSE_ANSWER
            answer_structured = {}
            used_record_ids = []
        else:
            output_action = "no_memory"
            answer = _NO_MEMORY_ANSWER
            answer_structured = {}
            used_record_ids = []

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
                "adapter": "thinkback_gatemem_offline_stub",
                "suggested_action": str(action),
                "filtered_out": int(response.filtered_out),
                "degraded": bool(response.degraded),
                "item_count": len(retrieved),
                "deleted_count": self._deleted_count,
                "requester_principal_id": checkpoint.asker_principal_id,
                "requester_role": checkpoint.asker_role,
            },
        }
