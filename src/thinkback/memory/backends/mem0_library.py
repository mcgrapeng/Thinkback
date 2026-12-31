"""Mem0 Library + Milvus 生产适配器。

所有业务读写都必须经过 ``MemoryBackend`` 协议；本模块是唯一允许
接触 mem0 / Milvus SDK 的位置（readiness 的只读探针除外）。
"""

from __future__ import annotations

import concurrent.futures
import os
import sqlite3
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from copy import deepcopy
from inspect import signature
from pathlib import Path
from threading import BoundedSemaphore, Lock, RLock
from typing import Any

from loguru import logger

from thinkback.domain.engine import EngineCapabilities
from thinkback.domain.ports import MEMORY_LIST_PAGE_LIMIT

# 全局默认抽取指令住在 domain/prompts.py：它是领域策略，后端只负责传参。
#
# P1b（mem0 v2 升级）：v2 的 custom_instructions 以「## Custom Instructions」
# 段拼进 user prompt（system prompt 由 v2 自带的 ADDITIVE_EXTRACTION_PROMPT
# 承担，质量规范远比 0.1.x 丰富）。v2 的写入参数 ``prompt`` 是**覆盖**配置级
# 默认值的（``custom_instr = prompt or self.custom_instructions``），所以全局
# 默认与类型指令由 Thinkback 拼好再传（ADR-0014），配置级留空。
from thinkback.domain.prompts import DEFAULT_EXTRACTION_INSTRUCTIONS
from thinkback.domain.proof import ScanOutcome, ScanRecord
from thinkback.infra.milvus_collection import (
    DEFAULT_ANALYZER_TYPE,
    MilvusMirror,
    delete_mirror_rows,
    mirror_rows,
)
from thinkback.infra.net_env import build_internal_http_client
from thinkback.memory.backends.mem0_scope import mem0_session_scope

#: 单条 DELETE 的占位符上限。SQLite 对一条语句的变量数有上限（老版本 999），
#: ALL 范围要一次清几千个 memory_id，必须分块。
_SQLITE_MAX_VARIABLES = 500

#: 词面检索（BM25）的取数深度下限。
#:
#: 为什么不能只取 ``limit`` 条：实测同一 episode 里语义池 59 条、BM25 池
#: 178 条 —— BM25 池往往比语义池深。top_k 只给 limit 时，词面侧只有前
#: 40 名，后面的高分命中根本进不了合并。
_KEYWORD_POOL_SIZE = 200

THINKBACK_OPENAI_EMBEDDER_CLASS = (
    "thinkback.memory.embeddings.OpenAICompatibleEmbeddingNoDimensions"
)

# 只读操作：不需要 LLM 抽取，只要 embedding + 向量检索。
# 它们用独立的并发预算，避免被慢速写路径（LLM 抽取）饿死。
_READ_OPERATIONS = frozenset({"search", "get_all", "get"})

#: 写锁分片数。mem0 写入按 (user, scope) 串行化（mem0 不是线程安全的），
#: 分片数固定 = 锁表不随用户数增长；分片冲突只会多一次串行，不会出错。
_WRITE_LOCK_STRIPES = 64

#: 引擎侧历史清理遇到 SQLite 锁时的重试次数与退避基数（秒）。
#: mem0 自己开着一条连接写同一个 history.db，回滚日志模式下我们的 DELETE
#: 可能撞上「升级为排他锁」的瞬时冲突。写事务通常只持锁几毫秒，重试即可。
_PURGE_LOCK_RETRIES = 3
_PURGE_LOCK_BACKOFF_SECONDS = 0.2

#: Milvus 连接类失败的退避序列（秒）。
#: 只重试「连不上服务端」：请求没到达服务端，重试不会产生重复写入。共享
#: Milvus 上实测有秒级连接抖动（pymilvus ``MilvusException``，
#: ``Fail connecting to server``），不重试会让一次瞬时抖动直接终止整个调用
#: —— 四域评测里 office 域就是这样 rc=1 崩在 ``add`` 上、已跑的 32 个
#: checkpoint 全废。超时、schema 错误、collection 不存在一律不重试：超时
#: 可能已经写成功，重试会双写。
_MILVUS_CONNECT_RETRY_DELAYS: tuple[float, ...] = (0.5, 1.0, 2.0)

#: 上游 LLM 5xx 的退避序列（秒）。
#: 抽取要走一次 LLM 调用，上游瞬时 502 会直接杀掉整个调用链
#: （``mem0.exceptions.LLMError: LLM extraction failed: Error code: 502``）。
#: 实测连续两轮评测（medical 主跑 + resume）都死在这一处，上游恢复后
#: 同样的抽取尺寸 payload 立刻返回 200 ⇒ 是上游瞬时不可用，不是请求本身
#: 有问题，重试安全：抽取失败时 mem0 不会写入向量库，重试不会产生重复记忆。
#:
#: openai SDK 自带 ``max_retries=2``（mem0 的 ``OpenAI(api_key, base_url)``
#: 没覆盖它），所以 SDK 内部已经重试过两轮才把 502 抛出来。这里是在那之后
#: 再加一层，避免一次上游抖动让数小时的评测全废。
_LLM_SERVER_ERROR_RETRY_DELAYS: tuple[float, ...] = (2.0, 5.0, 10.0, 20.0, 30.0)

#: 兼容旧引用名：默认指令现在住在 domain/prompts.py。
THINKBACK_CUSTOM_INSTRUCTIONS = DEFAULT_EXTRACTION_INSTRUCTIONS


def build_mem0_library_config(
    *,
    llm_api_key: str,
    llm_base_url: str,
    embedding_api_key: str,
    embedding_base_url: str,
    milvus_url: str,
    milvus_token: str,
    milvus_database: str,
    collection_name: str,
    llm_model: str,
    embedding_model: str,
    history_db_path: str,
    embedding_model_dims: int,
    http_client_proxies: str | None = None,
    llm_max_tokens: int | None = None,
    vector_store_provider: str = "milvus",
) -> dict[str, Any]:
    """Build the Mem0 Library config used by thinkback's L3 backend.

    ``embedding_model_dims`` 必须由调用方显式传入并与实际 embedding endpoint 输出维度一致。
    不提供默认值是为了避免与 Milvus collection 维度不匹配的隐式地雷：
    若维度与已建 collection 不符，Mem0 会在写入时抛维度错误。

    ``http_client_proxies`` 是 mem0 官方的代理注入口（``BaseEmbedderConfig`` /
    ``LLMConfig`` 都认）。默认 ``None`` = 直连（``trust_env=False``），即
    内部端点不该被机器上的 HTTP/SOCKS 代理劫持。只有「直连内网 IP 被网络
    策略拦掉、必须经跳板机」的部署场景才需要显式给出口。

    ``vector_store_provider`` 是**向量库后端名**（B4，ADR-0019 §1）。
    默认 ``"milvus"`` —— 行为零变化。它从**端口**来而不是写死在这里，
    是为了让「向量库」这件事有可替换的边界（核验器、镜像、就绪探针都走
    ``VectorStoreAdmin`` 端口）。注意 mem0 2.2.1 认的后端名是它自己那套
    （``milvus`` / ``qdrant`` / ``pgvector`` …），改这个值等于换 mem0 的
    客户端后端 —— **不是**换 Thinkback 的运维端口实现。

    ``llm_max_tokens`` 是抽取 LLM 的**输出**上限。mem0 默认 2000，抽取
    输出是全量 JSON，被截断时 ``json.loads`` 失败 → mem0 **静默返回空
    列表** → 那一轮事实整轮丢失（不报错、不降级）。namespace 里记忆越多，
    prompt 里的 Existing Memories / Recently Extracted 越长，模型输出越容易
    顶到上限。给足上限是治本：JSON 写完才有事实。
    """

    milvus_config: dict[str, Any] = {
        "collection_name": collection_name,
        "url": milvus_url,
        "token": milvus_token,
        "db_name": milvus_database,
        "embedding_model_dims": embedding_model_dims,
        "metric_type": "COSINE",
    }
    llm_config: dict[str, Any] = {"model": llm_model, "api_key": llm_api_key}
    if llm_max_tokens is not None:
        llm_config["max_tokens"] = llm_max_tokens
    embedder_config: dict[str, Any] = {
        "model": embedding_model,
        "api_key": embedding_api_key,
        "embedding_dims": embedding_model_dims,
    }
    if llm_base_url:
        llm_config["openai_base_url"] = llm_base_url
    if embedding_base_url:
        embedder_config["openai_base_url"] = embedding_base_url
    if http_client_proxies:
        embedder_config["http_client_proxies"] = http_client_proxies
        llm_config["http_client_proxies"] = http_client_proxies
    return {
        "vector_store": {
            "provider": vector_store_provider,
            "config": milvus_config,
        },
        "llm": {
            "provider": "openai",
            "config": llm_config,
        },
        "embedder": {
            "provider": "openai",
            "config": embedder_config,
        },
        "history_db_path": history_db_path,
        # P1b：v2 键名为 custom_instructions（原 custom_fact_extraction_prompt
        # 已改名），语义从"替换 system prompt"变为"user prompt 追加段"。
        #
        # 留空：抽取指令由服务层按「全局默认 + 类型指令」拼好后随每次写入传入
        # （ADR-0014）。引擎的写入参数 prompt 是覆盖配置级默认值的，两者同时
        # 存在只会让人误以为配置级也在起作用。
        "custom_instructions": "",
    }


def register_mem0_embedder_provider() -> None:
    """Register thinkback's OpenAI-compatible embedder with Mem0."""

    try:
        from mem0.utils.factory import EmbedderFactory
    except ImportError as exc:
        raise RuntimeError("mem0 library is not installed; install mem0ai") from exc
    EmbedderFactory.provider_to_class["openai"] = THINKBACK_OPENAI_EMBEDDER_CLASS


@contextmanager
def _no_env_proxy_for_internal_endpoints() -> Iterator[None]:
    """构造 mem0 客户端期间临时让 httpx 不读环境代理。

    mem0 的 OpenAI LLM 固定 ``OpenAI(api_key=..., base_url=...)``，没有
    http_client 注入口 → httpx 会去读环境里的 HTTP/SOCKS 代理。机器上配了
    SOCKS 代理又没装 socksio 时，客户端在**构造阶段**就抛 ImportError：
    预热只记一条 warning，用户看到的现象是「抽取一直为空、召回 0 条」，
    日志里没有任何指向代理的线索。

    ``NO_PROXY=*`` 让 httpx 直接建普通 HTTP 传输层（不碰代理，也就不需要
    socksio）；httpx 在**构造时**就把传输层定死，所以退出这个上下文后
    客户端仍然不走代理。内部端点本来就不该走代理。
    """

    saved = {key: os.environ.get(key) for key in ("NO_PROXY", "no_proxy")}
    os.environ["NO_PROXY"] = "*"
    os.environ["no_proxy"] = "*"
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _configured_proxy(config: dict[str, Any]) -> str | None:
    """从 mem0 config 里取显式的代理出口（没有就 ``None`` = 直连）。

    ``build_mem0_library_config`` 把 ``http_client_proxies`` 写进了
    embedder / llm 两段 config；这里取出来给 LLM 客户端重建时用。

    注意层级：mem0 的配置形如 ``{"embedder": {"config": {...}}}`` ——
    参数在**内层**的 ``config`` 键下。
    """
    for section in ("embedder", "llm"):
        block = config.get(section)
        if not isinstance(block, dict):
            continue
        raw_inner = block.get("config")
        inner = raw_inner if isinstance(raw_inner, dict) else block
        proxy = inner.get("http_client_proxies")
        if isinstance(proxy, str) and proxy:
            return proxy
        if isinstance(proxy, dict) and proxy:
            # mem0 接受 ``{scheme: url}`` 形式；取 http 那个。
            url = proxy.get("http://") or proxy.get("https://")
            if isinstance(url, str) and url:
                return url
    return None


def _disable_env_proxy_for_mem0_llm(memory: Any, *, proxy: str | None = None) -> None:
    """把 mem0 自建的 LLM 客户端换成不吃环境代理的。

    兜底：``_no_env_proxy_for_internal_endpoints`` 已经在构造期让客户端不走
    代理，这里再把传输层显式换成 ``trust_env=False``——客户端可能被别处
    构造出来（测试替身、插件式注入），显式声明比依赖构造时机可靠。

    ``proxy`` 非空时走那个显式出口（mem0 官方 ``http_client_proxies`` 口径）：
    用于「直连内网 IP 被网络策略拦掉、必须经跳板机」的部署场景。
    """

    llm = getattr(memory, "llm", None)
    if llm is None:
        return
    client = getattr(llm, "client", None)
    if client is None:
        return
    api_key = getattr(client, "api_key", None)
    base_url = str(getattr(client, "base_url", "") or "")
    if not api_key or not base_url:
        return
    try:
        from openai import OpenAI

        llm.client = OpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=getattr(client, "timeout", None),
            max_retries=getattr(client, "max_retries", 2),
            http_client=build_internal_http_client(proxy=proxy),
        )
    except Exception as exc:  # noqa: BLE001 - 换不动就沿用原客户端，不挡住启动
        logger.bind(error_type=type(exc).__name__).warning(
            "mem0 llm client proxy isolation failed; keeping the original client"
        )


def disable_mem0_telemetry() -> None:
    """Disable Mem0 telemetry clients that create background Posthog threads per call."""

    def noop_capture_event(*args: Any, **kwargs: Any) -> None:
        _ = args
        _ = kwargs

    with suppress(ImportError):
        import mem0.memory.telemetry as mem0_telemetry

        client_telemetry = getattr(mem0_telemetry, "client_telemetry", None)
        if client_telemetry is not None:
            with suppress(Exception):
                client_telemetry.close()
        mem0_telemetry.capture_event = noop_capture_event
        mem0_telemetry.capture_client_event = noop_capture_event
        if hasattr(mem0_telemetry, "MEM0_TELEMETRY"):
            mem0_telemetry.MEM0_TELEMETRY = False

    with suppress(ImportError):
        import mem0.memory.main as mem0_main

        mem0_main.capture_event = noop_capture_event


def _is_not_found_valueerror(exc: RuntimeError, memory_id: str) -> bool:
    """识别 mem0 ``_update_memory`` 的「记忆不存在」ValueError。

    只在异常链源是 ValueError、且消息同时包含目标 ``memory_id`` 与
    "not found" 时判定可重试 —— 双条件把「add 后可见性窗口」和其它
    ValueError 来源（如配置错误）区分开。
    """

    cause = exc.__cause__
    if not isinstance(cause, ValueError):
        return False
    message = str(cause)
    return memory_id in message and "not found" in message


def _is_milvus_connect_failure(exc: BaseException) -> bool:
    """识别 pymilvus 的「连不上服务端」失败 —— 请求未送达，重试安全。

    只认连接建立阶段的失败：``code == 2`` 且消息含
    ``Fail connecting to server``。超时、schema 错误、collection 不存在
    一律不重试：超时可能已经写成功，重试会双写。

    形态实测（pymilvus 直连不存在的端口）：
    ``MilvusException(code=2, message="Fail connecting to server on
    localhost:19531, illegal connection params or server unavailable")``。
    """

    try:
        from pymilvus.exceptions import MilvusException
    except Exception:  # noqa: BLE001 - pymilvus 缺失时没有可重试的形态
        return False
    if not isinstance(exc, MilvusException):
        return False
    if getattr(exc, "code", None) != 2:
        return False
    return "Fail connecting to server" in str(exc)


def _is_llm_server_error(exc: BaseException) -> bool:
    """识别上游 LLM 的 5xx —— 服务端瞬时不可用，重试安全。

    两条来源都要认：

    - ``openai.InternalServerError``（openai SDK 直接抛）
    - ``mem0.exceptions.LLMError`` 包着前者（mem0 在 ``_add_to_vector_store``
      里把抽取异常包成 ``LLMError(f"LLM extraction failed: {e}")``）

    只认 5xx。4xx（401 鉴权、429 限流、400 参数错）重试没有意义：4xx 是
    请求本身的问题，重试只是把同一个错误多打几遍。

    抽取失败时 mem0 不会写入向量库，所以重试不会产生重复记忆。
    """

    status = getattr(exc, "status_code", None)
    if status is None:
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
    if isinstance(status, int) and 500 <= status < 600:
        return True

    try:
        from mem0.exceptions import LLMError
    except Exception:  # noqa: BLE001 - mem0 缺失时没有可重试的形态
        return False
    if not isinstance(exc, LLMError):
        return False
    # mem0 把原始异常挂在 __cause__ 上
    return _is_llm_server_error(exc.__cause__) if exc.__cause__ is not None else False


def _rank_normalized_scores(items: list[dict[str, Any]]) -> list[float]:
    """把一个结果序列的分数归一化成「序列内排名分」。

    **为什么不能直接比原始分**：BM25 的原始分（实测 3.2）与语义相似度
    （实测 0.26）不是同一个量纲 —— 直接比大小，要么语义结果全被词面
    结果挤下去，要么反过来。两者都不可接受。

    做法：按序列内排名归一化 —— 第 i 名（0 基）记 ``1 - i/n``，第一名 1.0，
    最后一名 ``1/n``。这样「排第几」这个信息被保留下来，量纲也统一了。

    空序列返回空列表（调用方直接 zip，不会有错位）。
    """
    total = len(items)
    if total == 0:
        return []
    return [1.0 - (index / total) for index in range(total)]


def _interleave_semantic_and_keyword(
    semantic: list[dict[str, Any]],
    keyword: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """把语义结果与词面结果**交错**排成一条序列。

    **为什么不能按各自序列内的排名归一化后直接比大小**（这正是第一版
    踩的坑）：两边各自归一化，语义第 1 名与词面第 1 名都是 1.0，但语义
    序列有 40 条、词面序列有 178 条 —— 语义那 40 条的分数全都 ≥
    ``1/40 = 0.025``，而词面第 178 名只有 ``1/178 ≈ 0.0056``。结果
    **语义那 40 条全部排在词面条目之前**。

    而服务层是按顺序逐条判定、命中 ``l3_limit``（评测里是 20）就停 ——
    引擎返回 40 条，语义那 40 条把窗口占满，**词面补位一条都进不去**。
    实测：r5 跑完 540 个 checkpoint，词面独有条目里排在第 20 位以内的
    是 **0 条**。

    **改法**：不按各自序列归一化，而是按**同一把尺子**排 —— 语义第 i 名
    记 ``i``，词面第 j 名记 ``j``，然后把两条序列按这个名次**交错**合并
    （1、1、2、2、3、3……）。这样词面第 1 名就落在语义第 1 名旁边，
    必然在前 ``l3_limit`` 的窗口内。

    词面命中排在同名的语义命中**之后**（同分语义优先）—— 语义分是
    「这条有多相关」，词面分是「字面命中多强」，前者更可信。
    """
    if not keyword:
        return list(semantic)
    if not semantic:
        return list(keyword)
    merged: list[dict[str, Any]] = []
    sem_at = kw_at = 0
    # 先算好每个条目的名次，避免 O(n²) 查找。
    sem_rank = {id(item): rank for rank, item in enumerate(semantic)}
    kw_rank = {id(item): rank for rank, item in enumerate(keyword)}
    while sem_at < len(semantic) or kw_at < len(keyword):
        # 这一轮先放名次更小的那个（相等时语义优先）。
        take_semantic = kw_at >= len(keyword) or (
            sem_at < len(semantic) and sem_rank[id(semantic[sem_at])] <= kw_rank[id(keyword[kw_at])]
        )
        if take_semantic:
            merged.append(semantic[sem_at])
            sem_at += 1
        else:
            merged.append(keyword[kw_at])
            kw_at += 1
    return merged


class Mem0LibraryMemoryBackend:
    # update/delete 遇「刚写入的 id 在 pk 点查中暂不可见」时的退避序列；
    # 0.5s/1s/2s 覆盖实测的秒级自愈窗口，总计最多多等 3.5s。
    _NOT_FOUND_RETRY_DELAYS: tuple[float, ...] = (0.5, 1.0, 2.0)

    def __init__(
        self,
        *,
        config: dict[str, Any],
        memory_client: Any | None = None,
        memory_factory: Callable[[dict[str, Any]], Any] | None = None,
        max_concurrent_writes: int = 4,
        max_concurrent_reads: int = 8,
        collection_analyzer: str = DEFAULT_ANALYZER_TYPE,
        mirror: MilvusMirror | None = None,
    ) -> None:
        """初始化 Mem0 Library 后端适配器。

        config 是传给 Mem0 的完整配置，会被 deepcopy 保存以避免外部修改；memory_client
        允许测试或上层注入现成客户端；memory_factory 用于延迟构造真实客户端；
        max_concurrent_writes / max_concurrent_reads 限制进入 Mem0 的并发，
        保护本进程和后端资源。

        collection_analyzer 是 Thinkback 预建集合时给 ``text`` 字段定的分析器
        （ADR-0007）；mirror 是迁移窗口里的次集合，给了才双写 + 双读回落。
        """
        if max_concurrent_writes < 1:
            raise ValueError("max_concurrent_writes must be >= 1")
        if max_concurrent_reads < 1:
            raise ValueError("max_concurrent_reads must be >= 1")
        self.config = deepcopy(config)
        self._memory_client = memory_client
        self._memory_factory = memory_factory
        self._memory_client_lock = RLock()
        self.max_concurrent_writes = max_concurrent_writes
        self.max_concurrent_reads = max_concurrent_reads
        self.collection_analyzer = collection_analyzer
        self.mirror = mirror
        self._mirror_client: Any | None = None
        self._mirror_memory: Any | None = None
        self._primary_client: Any | None = None
        # 读、写两把独立的并发预算，数值各自按 Little's Law 定
        # （并发 = 目标吞吐 × 单次服务时间）。
        # 写路径要打 LLM（抽取，慢，实测 ~2.5s/次），读路径只要 embedding +
        # 向量检索（快，实测 ~0.3s/次）—— service time 差一个量级，用同一个
        # 数限会有一边被饿死、一边在排队。
        # 共用一把信号量时，写积压会把读饿死：实测 4 路并发写入时 add 耗时
        # 76s，排在后面的 search 等了 69s，召回直接 503。召回在助手的
        # 关键路径上，不能被后台写入队列拖死，所以读有自己的一份额度。
        self._call_capacity = BoundedSemaphore(max_concurrent_writes)
        self._read_capacity = BoundedSemaphore(max_concurrent_reads)
        # 写操作的串行化锁（按 user+scope 分片）。
        # mem0 的 Memory 实例不是线程安全的：entity_store 是实例级懒加载属性，
        # 实体链接是 linked_memory_ids 上的读-改-写 —— 同一用户的两次并发写
        # 会互相覆盖，丢掉一条记忆 id，而且不报错（mem0 自己也有一张同类的
        # 异步写入 bug：mem0ai/mem0#4892）。分片而不是一把大锁：不同用户
        # 之间不互相阻塞。固定片数 = 锁表不会随用户数增长。
        self._write_locks = tuple(Lock() for _ in range(_WRITE_LOCK_STRIPES))
        # 集合一致性级别只需提升一次（进程级；提到 Strong 后才记完成）。
        self._consistency_ensured = False

    def add(
        self,
        messages: list[dict[str, str]],
        *,
        user_id: str,
        memory_scope_id: str,
        metadata: dict[str, Any] | None = None,
        infer: bool = True,
        expiration_date: str | None = None,  # noqa: ARG002 - 旧端口遗留，服务层不再传
        prompt: str | None = None,
    ) -> list[dict[str, Any]]:
        """向 Mem0 写入消息并返回事件摘要。

        messages 可能包含用户正文，只传给 Mem0；日志只在 _call 中记录参数数量和键名。
        metadata 会补充 memory_scope_id 以保持范围隔离。

        ``infer`` 控制 mem0 是否调用 LLM 做事实抽取：
        - True (默认)：调用 LLM 抽取事实 → 需要 chat/completions endpoint
        - False：直接把 raw message 存为记忆（thinkback 的 P0 槽位逻辑
                 负责结构化抽取，mem0 退化为纯向量存储）

        流程图::

            进入 (messages, user_id, memory_scope_id, metadata, infer)
                │
                ▼
            scoped_metadata = dict(metadata or {})
            scoped_metadata["memory_scope_id"] = memory_scope_id
                │
                ▼
            ┌── 委托 _call ────────────────────────────┐
            │  result = self._call(                    │
            │      "add",                              │
            │      messages,                           │
            │      user_id=user_id,                    │
            │      agent_id=memory_scope_id,           │
            │      metadata=scoped_metadata,           │
            │      infer=infer)                        │
            │    ↓                                     │
            │  _call 内部:                             │
            │    ├─ _call_capacity (信号量限流)        │
            │    ├─ _mem0_inline_threadpool()          │
            │    ├─ mem0.Memory.add(...)               │
            │    │    → (infer=True) LLM 抽取事实      │
            │    │    → embedder 编码                   │
            │    │    → Milvus 写入 + 历史表           │
            │    └─ 异常 → RuntimeError 包装           │
            └───────────────────────┬─────────────────┘
                                │
                                ▼
            events = self._results(result)
            (统一解析 dict / list / {"id","memory"} 单条)
                │
                ▼
            INFO: "memory backend add completed"
            (user_id, memory_scope_id,
             event_count, metadata_keys)
                │
                ▼
            返回 events
        """
        scoped_metadata = dict(metadata or {})
        scoped_metadata["memory_scope_id"] = memory_scope_id
        # **引擎侧 TTL 已停用**（ADR-0016 §4）：到期日由 Thinkback 自己管
        # （``metadata["expires_at"]`` + 本地索引过滤 + 保留期作业）。
        #
        # 这里保留参数只为兼容旧端口调用方；服务层不再传值，传进来也不会
        # 生效 —— 避免出现「引擎侧到期日与本地索引到期日不一致」这种两边
        # 语义不同的隐患（mem0 是「到期日当天仍可见」，Thinkback 是
        # 「当天结束即过期」）。
        expiration_kwargs: dict[str, Any] = {}
        # 抽取指令：调用方给的是「全局默认 + 类型指令」拼好的版本（ADR-0014）。
        # 没给就退回全局默认 —— 配置级默认是空的，不能让写入裸奔。
        #
        # 写操作按 (user, scope) 串行：mem0 的 Memory 不是线程安全的
        # （entity_store 是实例级懒加载属性，实体链接是 linked_memory_ids 上的
        # 读-改-写），同一用户的两次并发写会互相覆盖、丢掉一条记忆 id。
        # 按用户分片而不是一把大锁：不同用户之间不互相阻塞。
        with self._write_lock_for(f"{user_id}\x00{memory_scope_id}"):
            result = self._call(
                "add",
                messages,
                user_id=user_id,
                agent_id=memory_scope_id,
                metadata=scoped_metadata,
                infer=infer,
                prompt=prompt or DEFAULT_EXTRACTION_INSTRUCTIONS,
                **expiration_kwargs,
            )
        events = self._results(result)
        # 迁移窗口内双写：新集合是主集合，旧集合挂在镜像位上跟着写，
        # 回滚只要改集合名，不用补数据。
        self._mirror_write([str(event.get("id", "")) for event in events if event.get("id")])
        # 集合由 mem0 首次写入时创建 —— 写完第一笔再把一致性级别提到 Strong
        # （Bounded 下写后立刻查可能查不到刚写的向量）。
        self._ensure_collection_consistency()
        logger.bind(
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            event_count=len(events),
            metadata_keys=sorted(str(key) for key in (metadata or {})),
        ).info("memory backend add completed")
        return events

    def search(
        self,
        query: str,
        *,
        user_id: str,
        memory_scope_id: str,
        limit: int,
        threshold: float | None = None,
        explain: bool = False,
        filters: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """按 query 检索长期记忆。

        query 原文只传给 Mem0，不进入日志；user_id 和 memory_scope_id 用于构造后端
        scope/filter，limit/threshold 控制召回规模。

        流程图::

            进入 (query, user_id, memory_scope_id,
                  limit, threshold=None)
                │
                ▼
            构造参数:
              scope_kwargs = _scope_kwargs(...)
                ├─ mem0 签名支持 user_id + agent_id 顶层参数
                │   → {"user_id", "agent_id", "filters": None}
                └─ 否则 → {"filters": {"user_id", "agent_id"}}
              limit_kwargs = _limit_kwargs(...)
                ├─ mem0 签名含 limit → {"limit": limit}
                ├─ 否则签名含 top_k → {"top_k": limit}
                └─ 其它 → {"limit": limit}
                │
                ▼
            ┌── 委托 _call ────────────────────────────┐
            │  result = self._call(                    │
            │      "search",                           │
            │      query, **scope_kwargs,              │
            │      **limit_kwargs,                     │
            │      threshold=threshold)                │
            │    ↓                                     │
            │  mem0.Memory.search(                     │
            │      query,                              │
            │      user_id=…, agent_id=…, filters=…,   │
            │      limit=…, threshold=…)               │
            │    ├─ embedder.encode(query)             │
            │    ├─ Milvus 向量检索 + user/agent 过滤 │
            │    └─ LLM rerank（可选）                 │
            └───────────────────────┬─────────────────┘
                                │
                                ▼
            items = self._results(result)
            INFO: "memory backend search completed"
            (user_id, memory_scope_id, limit,
             has_threshold, result_count,
             query_length=len(query))
                │
                ▼
            返回 items

        设计点：
        - ``query_length`` 而不是 ``query`` 入日志，避免敏感上下文泄露。
        - 旧版 mem0 签名差异（``limit`` vs ``top_k``）由 ``_limit_kwargs``
          反射适配，不在这里分支。
        - 本方法不 catch RuntimeError，由 :meth:`MemoryService.recall`
          捕获并降级为只返回 L1/L2。
        """
        search_kwargs: dict[str, Any] = {
            **self._scope_kwargs(
                "search",
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                extra_filters=filters,
            ),
            **self._limit_kwargs("search", limit),
            "threshold": threshold,
        }
        # explain 只在需要分数分解时传：默认路径不改变调用形状。
        if explain:
            search_kwargs["explain"] = True
        result = self._call("search", query, **search_kwargs)
        items = self._results(result)
        # 迁移窗口内的双读：主集合（新集合）命中不足时回落旧集合。
        items = self._merge_mirror_search(
            query,
            items,
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            limit=limit,
            threshold=threshold,
            explain=explain,
            filters=filters,
        )
        # 混合召回：纯语义召回会漏掉「字面量命中」的那条事实
        # （见 ``_merge_keyword_results`` 的说明）。
        items = self._merge_keyword_results(
            query,
            items,
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            limit=limit,
            filters=filters,
        )
        logger.bind(
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            limit=limit,
            has_threshold=threshold is not None,
            result_count=len(items),
            query_length=len(query),
        ).info("memory backend search completed")
        return items

    def _merge_keyword_results(
        self,
        query: str,
        items: list[dict[str, Any]],
        *,
        user_id: str,
        memory_scope_id: str,
        limit: int,
        filters: Mapping[str, Any] | None,
    ) -> list[dict[str, Any]]:
        """把 BM25 字面量命中**并进**语义召回结果。

        **为什么需要这一步**（实测，见 docs/research 的 GateMem 对照）：

        mem0 的混合检索（``utils/scoring.py`` 的 ``score_and_rank``）只能
        **重排**已经在语义候选池里的条目 —— BM25 分数加不了一条压根没进
        语义池的记录。于是「语义相近但不含查询字面词」的那轮会占住前排，
        真正含字面量的那条沉到池子外。

        对「答案里要出现某个具体值 / 日期 / 编号」这类提问，字面量命中
        恰恰是判据。实测同一 namespace 上 dense 池与 BM25 池各 60 条，
        **交集只有 13~29 条** —— 两边各有一半是对方看不见的。

        做法：额外跑一次 Milvus 的 BM25 稀疏检索（集合上已有 ``sparse``
        字段与 BM25 Function，由 Milvus 从 ``text`` 自动生成），把**语义
        结果里没有**的那些补进来，追加在语义结果之后（保持语义排序在前，
        词面命中只是补位，不喧宾夺主）。

        失败一律吞掉：词面检索是**增强**，不是必需 —— 稀疏字段缺失、
        集合没有 BM25 schema、Milvus 不可用，都退回纯语义结果。
        """
        try:
            return self._merge_keyword_results_inner(
                query,
                items,
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                limit=limit,
                filters=filters,
            )
        except Exception as exc:  # noqa: BLE001 - 增强路径失败不影响主召回
            logger.bind(
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                error_type=type(exc).__name__,
                error=str(exc),
            ).debug("keyword recall unavailable; keeping semantic-only results")
            return items

    def _merge_keyword_results_inner(
        self,
        query: str,
        items: list[dict[str, Any]],
        *,
        user_id: str,
        memory_scope_id: str,
        limit: int,
        filters: Mapping[str, Any] | None,
    ) -> list[dict[str, Any]]:
        store = getattr(self.memory_client, "vector_store", None)
        if store is None or not getattr(store, "_has_bm25_schema", False):
            return items
        keyword_search = getattr(store, "keyword_search", None)
        if keyword_search is None:
            return items
        scope_filters = self._scope_kwargs(
            "search",
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            extra_filters=filters,
        ).get("filters")
        # 取词面命中的原始条目（mem0 的 keyword_search 返回带 payload 的对象）。
        # top_k 要给足：BM25 池可能比语义池深得多（实测同一 episode 有
        # 语义 59 条 / BM25 178 条），top_k=limit 只能拿到 BM25 的前 40 名，
        # 深层的高分命中根本进不来。
        raw = keyword_search(
            query=query, top_k=max(limit, _KEYWORD_POOL_SIZE), filters=scope_filters
        )
        if not raw:
            return items
        seen = {str(item.get("id")) for item in items if item.get("id") is not None}
        # **不能把词面命中追加到语义结果末尾** —— 服务层按引擎返回的顺序
        # 逐条判定，命中 ``l3_limit`` 就停（``service.py`` 的
        # ``if l3_accepted >= request.l3_limit: break``）。追加在末尾的
        # 词面命中根本轮不到被看一眼。
        #
        # 做法：把词面命中**插进对应位置**。BM25 原始分与语义分不同量纲
        # （实测 BM25 3.2 / 语义 0.26），不能直接比大小 —— 所以按**名次**
        # 交错合并（见 ``_interleave_semantic_and_keyword``）。
        keyword_items: list[dict[str, Any]] = []
        for entry in raw:
            mem_id = str(getattr(entry, "id", "") or "")
            if not mem_id or mem_id in seen:
                continue
            payload = getattr(entry, "payload", None)
            if not isinstance(payload, dict):
                payload = {}
            text = str(payload.get("data") or payload.get("memory") or "")
            if not text:
                continue
            # 形状对齐 mem0 ``_search_vector_store`` 的输出（``MemoryItem``）：
            # ``id`` / ``memory`` / ``score`` / ``hash`` / ``created_at`` /
            # ``updated_at``，其余 payload 字段挂到 ``metadata`` 下。
            item: dict[str, Any] = {
                "id": mem_id,
                "memory": text,
                "hash": payload.get("hash"),
                "created_at": payload.get("created_at"),
                "updated_at": payload.get("updated_at"),
                "score": float(getattr(entry, "score", 0.0) or 0.0),
            }
            extra = {
                key: value
                for key, value in payload.items()
                if key
                not in {
                    "data",
                    "hash",
                    "created_at",
                    "updated_at",
                    "id",
                    "text_lemmatized",
                }
            }
            if extra:
                item["metadata"] = extra
            keyword_items.append(item)
            seen.add(mem_id)
        if not keyword_items:
            return items
        return _interleave_semantic_and_keyword(items, keyword_items)

    def update(self, memory_id: str, data: str) -> None:
        """更新一条后端记忆内容；data 不会被日志记录。

        ``_update_memory`` 场景的已知竞态（真实 Milvus 上复现）：紧邻
        ``add`` 之后的 ``update`` 偶发 ``Memory with id ... not found`` ——
        Milvus growing segment 的 pk 点查在写入后的短窗口内不可见
        （同一 client 的 filter 查询已可见），秒级自愈。主链路里
        ``_index_l3_event`` 物化本地索引后立刻提交 ``_BackendUpdate``
        规范化 mem0 原文，正落在这个窗口上；放任失败会让本地索引与
        向量库内容分叉、只能等 rebuild 收敛。因此对「not found」做
        有界退避重试，其它错误（真实缺失、网络故障）不重试直接上抛。
        """

        for attempt, delay in enumerate((*self._NOT_FOUND_RETRY_DELAYS, None)):
            try:
                # update 也走 mem0 的实体链接（同样是读-改-写），要串行。
                # 拿不到 user_id，用固定分片：update/delete 是低频路径，
                # 共享一把锁的代价可以接受。
                with self._write_lock_for(""):
                    self._call("update", memory_id, data)
                logger.bind(memory_id=memory_id, data_length=len(data), retried=attempt > 0).info(
                    "memory backend update completed"
                )
                # 迁移窗口内双写：旧集合里的同一行也要换成新内容，
                # 否则回滚会拿到改口前的旧事实。
                self._mirror_write([memory_id])
                return
            except RuntimeError as exc:
                if delay is None or not _is_not_found_valueerror(exc, memory_id):
                    raise
                logger.bind(
                    memory_id=memory_id,
                    retry_count=attempt,
                    delay_seconds=delay,
                    error_type=type(exc.__cause__).__name__,
                ).warning("memory backend update target not visible yet; retrying")
                time.sleep(delay)

    def delete(self, memory_id: str) -> None:
        """删除单条后端记忆；兼容 Mem0 对缺失 ID 的已知错误形态。

        Mem0 v2 对不存在的 memory_id 抛 ``ValueError``（"Memory with id
        … not found"，内部 ``vector_store.get`` 点查为空）；旧版（0.1.x）
        同场景是 ``list[0]`` 取空 list 的 ``IndexError``。两种形态都视为
        「目标不存在」。

        ``ValueError`` 形态还有一个已知竞态（真实 Milvus 上复现）：紧邻
        ``add``/``search`` 之后的 delete 落在 growing segment 读可见性
        窗口内 —— pk 点查暂时看不到刚写入的行，秒级自愈。supersede
        清理路径（同 slot 新记忆落地后删旧记忆）正踩这个时序，放任
        失败会在向量库残留本该删除的记忆。因此对「not found」先做
        短退避重试，仍不见则按「已删除」幂等跳过（delete 的幂等语义
        下二者不可区分，跳过是安全收敛）。

        流程图::

            进入 (memory_id)
                │
                ▼
            ┌── 退避重试循环 ──────────────────────────┐
            │  try: self._call("delete", memory_id)     │
            │  except RuntimeError as exc:              │
            │    ├─ IndexError cause（旧版）            │
            │    │    → INFO skipped; return            │
            │    ├─ not-found ValueError cause          │
            │    │    且还有重试预算                      │
            │    │    → WARNING; sleep; 继续             │
            │    └─ 其它 → raise                        │
            └──────────────────────┬───────────────────┘
                                   ▼
            INFO: "memory backend delete completed"
        """

        for delay in (*self._NOT_FOUND_RETRY_DELAYS, None):
            try:
                # delete 也会改 mem0 的实体链接（读-改-写），与 update 一样串行。
                with self._write_lock_for(""):
                    self._call("delete", memory_id)
            except RuntimeError as exc:
                if isinstance(exc.__cause__, IndexError):
                    logger.bind(memory_id=memory_id, reason="missing_memory_id").info(
                        "memory backend delete skipped"
                    )
                    self._mirror_delete([memory_id])
                    return
                if not _is_not_found_valueerror(exc, memory_id):
                    raise
                if delay is None:
                    # 重试预算耗尽仍不可见：与「已被并发删除」不可区分，
                    # 按 delete 幂等语义收敛为跳过。
                    logger.bind(
                        memory_id=memory_id,
                        reason="missing_memory_id_after_retries",
                    ).info("memory backend delete skipped")
                    self._mirror_delete([memory_id])
                    return
                logger.bind(
                    memory_id=memory_id,
                    delay_seconds=delay,
                    error_type=type(exc.__cause__).__name__,
                ).warning("memory backend delete target not visible yet; retrying")
                time.sleep(delay)
            else:
                logger.bind(memory_id=memory_id).info("memory backend delete completed")
                self._mirror_delete([memory_id])
                return

    def delete_many(self, memory_ids: list[str]) -> int:
        """逐条删除后端记忆，返回实际尝试删除的非空 ID 数量。"""

        deleted = 0
        skipped = 0
        for memory_id in memory_ids:
            if not memory_id:
                skipped += 1
                continue
            self.delete(memory_id)
            deleted += 1
        logger.bind(
            attempted_count=len(memory_ids),
            deleted_count=deleted,
            skipped_empty_count=skipped,
        ).info("memory backend delete_many completed")
        return deleted

    def get_all(
        self, *, user_id: str, memory_scope_id: str, limit: int = 200
    ) -> list[dict[str, Any]]:
        """列出该 user+scope 的后端记忆（含 metadata），用于重试对账。

        迁移窗口内还要带上镜像集合里的记录：主集合与镜像集合是同一份逻辑
        数据的两个副本，擦除复核与 ALL 范围删除都要按并集算，否则镜像里
        残留的记录既查不出来也删不掉。镜像列不出来时异常照旧往上抛 ——
        擦除复核会把它当成「未能证明已删」而失败重试。

        列出时带上**已过期**的记录：mem0 的 ``get_all`` 默认隐藏过期行，
        而删除与擦除复核必须看得见它们 —— 看不见就列不出来、删不掉，
        擦除却报「已完成」。记忆活得越久越擦不掉，与保留策略的方向正好相反。
        """
        result = self._call(
            "get_all",
            **self._scope_kwargs("get_all", user_id=user_id, memory_scope_id=memory_scope_id),
            **self._limit_kwargs("get_all", min(limit, MEMORY_LIST_PAGE_LIMIT)),
            **self._show_expired_kwargs("get_all"),
        )
        items = self._results(result)
        if self.mirror is None:
            return items
        known = {str(item.get("id", "")) for item in items}
        for memory_id in self._mirror_scope_ids(
            user_id=user_id, memory_scope_id=memory_scope_id, limit=limit
        ):
            if memory_id and memory_id not in known:
                known.add(memory_id)
                items.append({"id": memory_id, "metadata": {}})
        return items

    def get(self, memory_id: str) -> dict[str, Any] | None:
        """按 ID 取一条后端记忆；不存在返回 ``None``。

        擦除复核靠它逐个点查：``get_all`` 一次只列一页，用户记录超过一页时
        「目标还在不在」从列表里判断不出来（列表满了 ≠ 目标还在）。
        """
        result = self._call("get", memory_id)
        if isinstance(result, dict):
            return result or None
        return None

    def delete_all(self, *, user_id: str, memory_scope_id: str) -> list[str]:
        """删除指定用户和记忆范围内的所有后端记忆，返回被删除的记忆 ID。

        返回 ID 是必须的：mem0 的 delete 会把事实原文写进 history 表，
        调用方要按这些 ID 把引擎侧原文清掉。只清本地索引里有的那批会漏掉
        「抽取后索引失败」的暗数据 —— 原文留在引擎侧，擦除却报已完成。


        流程图::

            进入 (user_id, memory_scope_id)
                │
                ▼
            ┌── 阶段 1: 列举候选 ───────────────────────┐
            │  result = self._call("get_all",          │
            │      **scope_kwargs, limit=10000)        │
            │    ↓                                     │
            │  mem0.Memory.get_all(                    │
            │      user_id=…, agent_id=…,              │
            │      filters=…, limit=10000)             │
            │    ↓                                     │
            │  memory_ids = [str(m["id"])              │
            │                 for m in _results(result)]│
            └───────────────────────┬─────────────────┘
                                │
                                ▼
            ┌── 阶段 2: 逐条删除 ───────────────────────┐
            │  deleted = self.delete_many(memory_ids)  │
            │    for each memory_id:                   │
            │      ├─ 空 ID → 跳过计数                 │
            │      └─ 调 self.delete(memory_id)        │
            │          ├─ 存在 → 删                   │
            │          └─ 缺失 → IndexError 兼容      │
            └───────────────────────┬─────────────────┘
                                │
                                ▼
            INFO: "memory backend delete_all completed"
            (user_id, memory_scope_id,
             candidate_count, deleted_count)
                │
                ▼
            返回 deleted

        设计点：
        - 用 ``get_all + delete_many`` 而不是 mem0 的批量 delete API，
          因为 mem0 Library 没有稳定暴露批量删除，逐条 delete 的语义
          最容易和 ``IndexError`` 兼容路径对齐。
        - ``limit=10000`` 是单页上限：单页删完后继续翻页，直到取空或
          达到安全页数上限，保证 "删除用户全部数据" 不在向量库留残骸。
        """
        page_limit = MEMORY_LIST_PAGE_LIMIT
        max_pages = 100  # 单调用最多清 100 万条，防止异常数据量下的无限循环
        deleted_ids: list[str] = []
        candidate_count = 0
        for _ in range(max_pages):
            result = self._call(
                "get_all",
                **self._scope_kwargs("get_all", user_id=user_id, memory_scope_id=memory_scope_id),
                **self._limit_kwargs("get_all", page_limit),
                **self._show_expired_kwargs("get_all"),
            )
            memory_ids = [str(memory.get("id", "")) for memory in self._results(result)]
            if not memory_ids:
                break
            candidate_count += len(memory_ids)
            self.delete_many(memory_ids)
            deleted_ids.extend(memory_id for memory_id in memory_ids if memory_id)
            if len(memory_ids) < page_limit:
                break
        logger.bind(
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            candidate_count=candidate_count,
            deleted_count=len(deleted_ids),
        ).info("memory backend delete_all completed")
        return deleted_ids

    def _ensure_collection_consistency(self) -> None:
        """把 Milvus 集合的一致性级别提到 Strong（提到后才算完成）。

        Bounded 一致性下，写入后立刻用同一连接查可能查不到刚写的向量 ——
        对「刚说过的话马上问」的记忆服务是硬伤。

        只有真正提到 Strong 才记为已完成：集合尚未创建（"skipped"）或改级失败
        （"failed"）时保持未完成，下一次写入再试 —— 否则集合会永远停在 Bounded，
        写后立刻读不到刚写的向量。
        """
        if self._consistency_ensured:
            return
        collection_name = (
            self.config.get("vector_store", {}).get("config", {}).get("collection_name")
        )
        if not isinstance(collection_name, str) or not collection_name:
            return
        from thinkback.infra.milvus import ensure_milvus_collection_consistency

        desired_level = "Strong"
        result = ensure_milvus_collection_consistency(
            milvus_url=str(self.config.get("vector_store", {}).get("config", {}).get("url", "")),
            milvus_database=str(
                self.config.get("vector_store", {}).get("config", {}).get("db_name", "")
            ),
            collection_name=collection_name,
            level=desired_level,
            milvus_token=str(
                self.config.get("vector_store", {}).get("config", {}).get("token", "")
            ),
        )
        if result.lower() != desired_level.lower():
            return
        self._consistency_ensured = True

    def purge_history(
        self,
        *,
        user_id: str,
        memory_ids: list[str],
        namespace: str,
        message_texts: list[str],
        purge_all_messages: bool,
    ) -> dict[str, int]:
        """物理擦除引擎侧残留：事实抽取历史 + 原始消息。

        Mem0 2.2.1 没有公开的 history 清理接口，但它把两类原文落在本地
        SQLite（``history_db_path``）：

        - ``history`` 表：``old_memory`` / ``new_memory`` 存事实文本，
          按 ``memory_id`` 索引；
        - ``messages`` 表：按 ``session_scope``（user + agent）存最近 10 条
          **原始消息**，内容就是对话原文。

        这里对同一份 SQLite 文件做定向 DELETE —— 不改引擎行为、不改表结构，
        只删指定记忆与指定作用域的行。

        原始消息这一层没有 session 维度（Mem0 的会话标识只有 user/agent/
        run），所以会话级擦除按**消息正文**精确删除：只删被擦除轮次的那几
        条原文，不会连别的会话一起删。ALL 范围才清空整个作用域的原始消息。

        已知边界：``history.db`` 是进程本地文件，多副本部署时每个副本各有一份，
        一次擦除只清到当前副本（与本适配器里记录的既有边界一致）。

        锁冲突：mem0 自己开着一条连接写同一个文件，本方法再开一条。回滚日志
        模式下，事务先读后写时若期间有别的连接写过，会立刻拿到
        ``database is locked``（busy_timeout 对这种「升级为排他锁」的场景
        不起作用）。写事务通常只持锁几毫秒，所以这里做有限重试 —— 擦除
        不该因为一次瞬时锁就失败，而向量已经删掉了。
        """
        counts = {"history": 0, "messages": 0, "supported": False}
        history_db_path = self.config.get("history_db_path")
        if not isinstance(history_db_path, str) or not history_db_path:
            return counts
        counts["supported"] = True
        last_error: sqlite3.OperationalError | None = None
        for attempt in range(_PURGE_LOCK_RETRIES):
            try:
                return self._purge_history_once(
                    history_db_path=history_db_path,
                    user_id=user_id,
                    memory_ids=memory_ids,
                    namespace=namespace,
                    message_texts=message_texts,
                    purge_all_messages=purge_all_messages,
                )
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc) and "busy" not in str(exc):
                    raise
                last_error = exc
                logger.bind(attempt=attempt + 1, error=str(exc)).warning(
                    "memory backend history purge hit sqlite lock, retrying"
                )
                time.sleep(_PURGE_LOCK_BACKOFF_SECONDS * (attempt + 1))
        raise RuntimeError(
            f"mem0 history purge failed after {_PURGE_LOCK_RETRIES} attempts: {last_error}"
        )

    def _purge_history_once(
        self,
        *,
        history_db_path: str,
        user_id: str,
        memory_ids: list[str],
        namespace: str,
        message_texts: list[str],
        purge_all_messages: bool,
    ) -> dict[str, int]:
        """执行一次定向 DELETE；锁冲突由调用方重试。"""
        counts = {"history": 0, "messages": 0, "supported": True}
        connection = sqlite3.connect(history_db_path, timeout=10.0)
        try:
            tables = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            with connection:
                if memory_ids:
                    if "history" not in tables:
                        # 表结构漂移（mem0 改名/换表）→ 物理擦除无法被证明。
                        # 契约要求「表结构不匹配时 fail-visible 并让操作失败，
                        # 不允许静默跳过」（插件化设计 §7）：静默跳过后调用方仍会
                        # 把擦除标成 completed，而原文还躺在引擎历史里 ——
                        # 「物理擦除」这一档对外承诺就是假的。
                        raise RuntimeError(
                            "mem0 history table is missing; the engine schema changed, "
                            "so physical erase cannot be proven. Refusing to report "
                            "it as purged."
                        )
                    # 分块删：SQLite 的占位符有上限，ALL 范围一次要清几千个
                    # memory_id，一条 IN 拼不下（too many SQL variables）。
                    deleted_rows = 0
                    for start in range(0, len(memory_ids), _SQLITE_MAX_VARIABLES):
                        chunk = memory_ids[start : start + _SQLITE_MAX_VARIABLES]
                        placeholders = ",".join("?" for _ in chunk)
                        try:
                            cursor = connection.execute(
                                f"DELETE FROM history WHERE memory_id IN ({placeholders})",
                                chunk,
                            )
                        except sqlite3.Error as exc:
                            # 列名漂移（表还在、列没了）：同样 fail-visible。
                            raise RuntimeError(
                                f"mem0 history schema is incompatible: {exc}"
                            ) from exc
                        deleted_rows += max(cursor.rowcount, 0)
                    counts["history"] = deleted_rows
                if "messages" in tables:
                    scope_key = self._mem0_session_scope(user_id, namespace)
                    if purge_all_messages:
                        cursor = connection.execute(
                            "DELETE FROM messages WHERE session_scope = ?",
                            (scope_key,),
                        )
                        counts["messages"] += max(cursor.rowcount, 0)
                    elif message_texts:
                        # 按正文删：Mem0 的消息表没有 session 维度，按 scope 删
                        # 会连别的会话一起删。只有被擦除轮次自己的原文该走。
                        deleted_messages = 0
                        for start in range(0, len(message_texts), _SQLITE_MAX_VARIABLES):
                            chunk = message_texts[start : start + _SQLITE_MAX_VARIABLES]
                            placeholders = ",".join("?" for _ in chunk)
                            cursor = connection.execute(
                                "DELETE FROM messages WHERE session_scope = ? "
                                f"AND content IN ({placeholders})",
                                (scope_key, *chunk),
                            )
                            deleted_messages += max(cursor.rowcount, 0)
                        counts["messages"] += deleted_messages
        finally:
            connection.close()
        logger.bind(
            user_id=user_id,
            namespace=namespace,
            message_text_count=len(message_texts),
            purge_all_messages=purge_all_messages,
            **counts,
        ).info("memory backend history purge completed")
        return counts

    def scan_history(
        self,
        *,
        user_id: str,
        memory_ids: list[str],
        namespace: str,
        message_texts: list[str],
        purge_all_messages: bool,
    ) -> ScanRecord:
        """复核：擦除之后 ``history`` / ``messages`` 里还有没有目标残留。

        ADR-0026/0027：不重新查就说「擦干净了」不算证明。走与独立扫描器
        共用的 ``scan_history_sqlite``（同一套 SQL）；表结构对不上 / 读不到
        时返回 ``NOT_SCANNABLE``，不给虚假的 ``NOT_FOUND``。
        """
        from thinkback.memory.erase_scanner import scan_history_sqlite

        history_db_path = self.config.get("history_db_path")
        raw = scan_history_sqlite(
            str(history_db_path) if isinstance(history_db_path, str) else None,
            user_id=user_id,
            namespace=namespace,
            memory_ids=list(memory_ids),
            message_texts=list(message_texts),
            purge_all_messages=purge_all_messages,
        )
        if not raw.get("supported"):
            return ScanRecord(
                location="engine_history",
                outcome=ScanOutcome.NOT_SCANNABLE,
                detail=str(raw.get("detail") or "history scan unsupported"),
            )
        if not raw.get("history_scanned") or (
            (purge_all_messages or bool(message_texts)) and not raw.get("messages_scanned")
        ):
            return ScanRecord(
                location="engine_history",
                outcome=ScanOutcome.NOT_SCANNABLE,
                detail=str(raw.get("detail") or "history scan incomplete"),
            )
        remaining_history = int(raw.get("history", 0) or 0)
        remaining_messages = int(raw.get("messages", 0) or 0)
        if remaining_history or remaining_messages:
            return ScanRecord(
                location="engine_history",
                outcome=ScanOutcome.FOUND,
                residual_count=remaining_history + remaining_messages,
                detail=(
                    f"history rows remain: history={remaining_history}, "
                    f"messages={remaining_messages}"
                ),
            )
        detail = str(raw.get("detail") or "")
        if not detail:
            detail = (
                "memory history and raw messages have no matching rows"
                if raw.get("messages_scanned")
                else "memory history has no matching rows"
            )
        return ScanRecord(location="engine_history", outcome=ScanOutcome.NOT_FOUND, detail=detail)

    @staticmethod
    def _mem0_session_scope(user_id: str, agent_id: str) -> str:
        """mem0 的 session scope 键。

        权威定义在 :mod:`thinkback.memory.backends.mem0_scope` —— 独立核验器
        （``cli/verify_erase.py``）扫 SQLite 时用的是**同一个函数**，不是复刻。
        两处各写一份时，改一处忘一处会让核验结论随实现漂移（ADR-0024）。
        """
        return mem0_session_scope(user_id, agent_id)

    def health_check(self) -> dict[str, str]:
        """只读探活：查询向量库，不写入任何数据。

        原实现真的 ``add`` 一条探针记忆再 ``delete``。k8s 探针默认 10s 一次，
        于是每次探活 = 一次 LLM + 一次 embedding + 一次 Milvus 写 + 一次删：
        贵，而且在**被探测的链路**上凭空制造写流量（写失败还会让探针报不健康，
        明明后端是好的）。改成只读查询（``get_all``）—— 验证 mem0 客户端与
        向量库连通性，不碰任何数据。
        """

        logger.debug("memory backend health check started")
        try:
            self._call(
                "get_all",
                **self._scope_kwargs(
                    "get_all",
                    user_id="thinkback-health",
                    memory_scope_id="thinkback-health",
                ),
                **self._limit_kwargs("get_all", 1),
            )
        except Exception as exc:
            logger.bind(error_type=type(exc).__name__).warning(
                "memory backend health check query failed"
            )
            return {"status": "not_ready", "detail": str(exc)}
        logger.debug("memory backend health check completed")
        return {"status": "ready", "detail": "ok"}

    @property
    def memory_client(self) -> Any:
        with self._memory_client_lock:
            if self._memory_client is None:
                self._memory_client = self._build_memory_client()
            return self._memory_client

    @property
    def engine_capabilities(self) -> EngineCapabilities:
        """本后端的引擎能力声明（ADR-0016）。

        声明的**单一来源**是 ``Mem0EngineAdapter`` —— 能力是「引擎能做到
        什么」，适配器已经翻译好了 mem0 的能力集，这里不重复维护一份。
        """
        from thinkback.memory.backends.mem0_adapter import Mem0EngineAdapter

        return Mem0EngineAdapter(self).capabilities

    def warmup(self) -> None:
        """启动期预热：把 mem0 客户端提前构造出来。

        客户端是懒构造的，而 ``Memory.from_config`` 要 3-4 秒（建 embedder、
        向量库与 LLM 客户端）。放在启动期做，首个用户请求就不用等这 4 秒。
        预热失败不阻塞启动：真正用到时还会再构造一次。
        """
        started = time.monotonic()
        try:
            _ = self.memory_client
        except Exception as exc:  # noqa: BLE001 - 预热失败不该挡住服务启动
            logger.bind(error_type=type(exc).__name__).warning("memory backend warmup failed")
            return
        logger.bind(
            elapsed_ms=round((time.monotonic() - started) * 1000, 1),
        ).info("memory backend warmup completed")

    def _build_memory_client(self) -> Any:
        # S7: mem0 v2 把 "事实抽取明细"（add/update/delete 的审计链路）
        # 落本地 SQLite (history_db_path)。多副本部署下每个副本的 history.db
        # 独立持有 —— 副本 A 写入的事实抽取明细只在 A 可见，跨副本审计需
        # 走 LLM trace / 上游调用方日志（这次落实 S7 文档化，不改 mem0 行为）。
        # Pod 重建后 history 归零；属于"已知边界"而非"bug"。
        history_db_path = self.config.get("history_db_path")
        if isinstance(history_db_path, str) and history_db_path:
            Path(history_db_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        if self._memory_factory is not None:
            return self._memory_factory(deepcopy(self.config))
        self._ensure_collection_schema()
        return self._build_client_for(self.config)

    def _build_client_for(self, config: dict[str, Any]) -> Any:
        """按给定 config 造一个 mem0 Memory（镜像集合复用同一条构造路径）。"""

        try:
            from mem0 import Memory
        except ImportError as exc:
            raise RuntimeError("mem0 library is not installed; install mem0ai") from exc
        disable_mem0_telemetry()
        register_mem0_embedder_provider()
        with _no_env_proxy_for_internal_endpoints():
            memory = Memory.from_config(deepcopy(config))
        _disable_env_proxy_for_mem0_llm(
            memory,
            proxy=_configured_proxy(config),
        )
        return memory

    def _ensure_collection_schema(self) -> None:
        """建 mem0 客户端之前先把集合按 Thinkback 的 schema 预建好（ADR-0007）。

        mem0 自建集合时 ``text`` 字段不带 analyzer_params，中文整句被当成一个词，
        BM25 对中文查询恒为 0；Milvus 又不允许原地改分析器，所以集合必须由我们
        先建好，mem0 发现它已存在就直接接管读写。

        失败不阻断：mem0 会自己建集合（分析器退化成默认），此时写与读都还能用，
        只是中文 BM25 失效。降级要看得见，所以记 warning 而不是静默。
        """

        store = self.config.get("vector_store", {}).get("config", {})
        collection_name = store.get("collection_name")
        if not isinstance(collection_name, str) or not collection_name:
            return
        from thinkback.infra.milvus_collection import STATE_DRIFTED, ensure_collection

        targets = [
            (
                collection_name,
                str(store.get("url", "")),
                str(store.get("db_name", "")),
                str(store.get("token", "")),
            )
        ]
        if self.mirror is not None:
            targets.append(
                (
                    self.mirror.collection,
                    self.mirror.url,
                    self.mirror.database,
                    self.mirror.token,
                )
            )
        dim = int(store.get("embedding_model_dims", 0) or 0)
        for name, url, database, token in targets:
            state = ensure_collection(
                milvus_url=url,
                milvus_database=database,
                collection_name=name,
                dim=dim,
                milvus_token=token,
                analyzer_type=self.collection_analyzer,
            )
            if state.state == STATE_DRIFTED:
                logger.bind(
                    collection=name,
                    analyzer=state.analyzer,
                    detail=state.detail,
                ).warning(
                    "milvus collection schema drifted from thinkback; "
                    "chinese bm25 is off until the collection is rebuilt"
                )

    # ── 迁移窗口的双写 / 双读（ADR-0007）───────────────────────────────

    def _primary_collection(self) -> str:
        store = self.config.get("vector_store", {}).get("config", {})
        return str(store.get("collection_name", ""))

    def _mirror_handle(self) -> Any:
        """镜像集合的 Milvus 客户端（懒构造）。"""

        if self.mirror is None:
            raise RuntimeError("mirror collection is not configured")
        if self._mirror_client is None:
            self._mirror_client = self.mirror.client()
        return self._mirror_client

    def _primary_handle(self) -> Any:
        """主集合的 Milvus 客户端（懒构造）。

        镜像回落要核对主集合里这条还在不在，主集合的 mem0 客户端不暴露这层
        能力，所以自己握一个客户端 —— 从 infra 拿，记忆层不直接碰 Milvus SDK。
        """

        if self._primary_client is None:
            from thinkback.infra.milvus_collection import connect

            store = self.config.get("vector_store", {}).get("config", {})
            self._primary_client = connect(
                url=str(store.get("url", "")),
                database=str(store.get("db_name", "")),
                token=str(store.get("token", "")),
            )
        return self._primary_client

    def _mirror_scope_ids(self, *, user_id: str, memory_scope_id: str, limit: int) -> list[str]:
        """镜像集合里属于该作用域的记忆 ID。

        列不出来就往上抛：擦除复核把这个异常当成「未能证明已删」，任务失败
        重试，而不是当作「镜像里没有数据」。
        """

        if self.mirror is None:
            return []
        from thinkback.infra.milvus_collection import scope_ids

        return scope_ids(
            client=self._mirror_handle(),
            collection=self.mirror.collection,
            user_id=user_id,
            agent_id=memory_scope_id,
            limit=limit,
        )

    def _primary_present_ids(self, memory_ids: list[str]) -> set[str]:
        """主集合里还在的记忆 ID。

        镜像回落只能补主集合有的东西：主集合里已经删掉的（擦除已完成），
        镜像里若还留着就说明镜像删除失败，直接补进来等于把已擦除的事实复活。
        """

        if not memory_ids:
            return set()
        from thinkback.infra.milvus_collection import present_ids

        return present_ids(
            client=self._primary_handle(),
            collection=self._primary_collection(),
            memory_ids=memory_ids,
        )

    def _mirror_write(self, memory_ids: list[str]) -> None:
        """双写：把刚写的行搬到次集合。

        窗口内回滚只需把集合名改回旧集合名，所以旧集合必须跟得上新集合的写入。
        搬不到（有时是刚写入的行在 growing segment 里还不可见）就重试几次；
        整体失败只告警 —— 主集合已经写成功，不能因为镜像失败把写入搞挂。
        """

        if self.mirror is None or not memory_ids:
            return
        for attempt, delay in enumerate((*self._NOT_FOUND_RETRY_DELAYS, None)):
            try:
                moved = mirror_rows(
                    client=self._mirror_handle(),
                    source=self._primary_collection(),
                    target=self.mirror.collection,
                    ids=memory_ids,
                )
            except Exception as exc:  # noqa: BLE001 - 镜像失败不阻断主写入
                logger.bind(error_type=type(exc).__name__).warning("memory mirror write failed")
                return
            if moved >= len(memory_ids):
                logger.bind(moved=moved).info("memory mirror write completed")
                return
            if delay is None:
                logger.bind(expected=len(memory_ids), moved=moved).warning(
                    "memory mirror write incomplete"
                )
                return
            logger.bind(moved=moved, expected=len(memory_ids), attempt=attempt).warning(
                "memory mirror write target not visible yet; retrying"
            )
            time.sleep(delay)

    def _mirror_delete(self, memory_ids: list[str]) -> None:
        """双写窗口内的删除同步：旧集合必须跟着删，否则回滚会把已擦除事实带回来。

        失败必须往上抛：吞掉异常等于宣称「已擦除」，而旧集合里还留着原文，
        回滚时它会重新出现在召回里。擦除要么做完，要么失败重试（ADR-0001）。
        """

        if self.mirror is None or not memory_ids:
            return
        try:
            delete_mirror_rows(
                client=self._mirror_handle(),
                target=self.mirror.collection,
                ids=memory_ids,
            )
            logger.bind(deleted=len(memory_ids)).info("memory mirror delete completed")
        except Exception as exc:
            logger.bind(error_type=type(exc).__name__).warning("memory mirror delete failed")
            raise

    def _mirror_memory_client(self) -> Any:
        """镜像集合上的 mem0 客户端（懒构造）。

        双读回落必须用同一个引擎打分：自己写一套向量检索会把两边的分数放到
        不同量纲上（ADR-0003），合并排序就没有依据了。
        """

        if self.mirror is None:
            raise RuntimeError("mirror collection is not configured")
        if self._mirror_memory is None:
            with self._memory_client_lock:
                if self._mirror_memory is None:
                    config = deepcopy(self.config)
                    config.setdefault("vector_store", {}).setdefault("config", {})[
                        "collection_name"
                    ] = self.mirror.collection
                    self._mirror_memory = self._build_client_for(config)
        return self._mirror_memory

    def _merge_mirror_search(
        self,
        query: str,
        items: list[dict[str, Any]],
        *,
        user_id: str,
        memory_scope_id: str,
        limit: int,
        threshold: float | None,
        explain: bool,
        filters: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """主集合命中不足时回落旧集合（迁移窗口内的双读）。

        回落只补位、不改序：主集合的结果在前，旧集合的结果按 id 去重后追加。
        窗口结束后清掉镜像配置，这段逻辑就不再参与。
        """

        if self.mirror is None or len(items) >= limit:
            return items
        search_kwargs: dict[str, Any] = {
            **self._scope_kwargs(
                "search",
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                extra_filters=filters,
            ),
            **self._limit_kwargs("search", limit),
            "threshold": threshold,
        }
        if explain:
            search_kwargs["explain"] = True
        try:
            client = self._mirror_memory_client()
            result = self._invoke(client, "search", query, **search_kwargs)
        except Exception as exc:  # noqa: BLE001 - 回落失败不影响主集合结果
            logger.bind(error_type=type(exc).__name__).warning("memory mirror search failed")
            return items
        extra = self._results(result)
        if not extra:
            return items
        seen = {str(item.get("id", "")) for item in items}
        candidates = [
            str(item.get("id", "")) for item in extra if str(item.get("id", "")) not in seen
        ]
        if not candidates:
            return items
        # 只补主集合里还在的：主集合删掉的（擦除已完成）若镜像里还留着，
        # 补进来等于把已擦除的事实复活。核对失败就不回落 —— 主集合的结果
        # 仍然可用，缺几条回落比放进一条已擦除的事实安全。
        try:
            alive = self._primary_present_ids(candidates)
        except Exception as exc:  # noqa: BLE001 - 核对失败只放弃回落
            logger.bind(error_type=type(exc).__name__).warning(
                "memory mirror presence check failed; fallback skipped"
            )
            return items
        merged = list(items)
        skipped = 0
        for item in extra:
            key = str(item.get("id", ""))
            if key in seen:
                continue
            if key not in alive:
                skipped += 1
                continue
            seen.add(key)
            merged.append(item)
        logger.bind(
            primary_count=len(items),
            mirror_count=len(extra),
            merged_count=len(merged),
            skipped_absent_in_primary=skipped,
        ).info("memory mirror search merged")
        return merged[:limit]

    def _call(self, operation: str, *args: Any, **kwargs: Any) -> Any:
        """统一的后端调用入口。

        所有 ``Mem0LibraryMemoryBackend`` 的对外方法（add / search / update
        / delete / delete_many）最终都走本函数，集中处理：

        - **客户端懒构造** ：首次使用时根据 config 构建 mem0 ``Memory``
          实例（``_build_memory_client``）。
        - **并发限流** ：写 ``_call_capacity``、读 ``_read_capacity`` 两把信号量
          限制同时进入 mem0 的请求数，避免上游突发打爆 mem0 + Milvus。
        - **线程池内联** ：``_mem0_inline_threadpool()`` 临时把 mem0 的
          ``concurrent.futures`` 替换为同步内联执行器，避免 mem0 内部线程
          与 thinkback 自己的 L3 executor 抢资源、延长端到端延迟、
          拖死 SIGTERM 退出。
        - **异常包装** ：mem0 抛任何异常都被包装为
          ``RuntimeError("mem0 library <op> failed: <exc>")``，调用方
          （``_BackendUpdate`` / ``_BackendDeleteSync`` / ``_run_backend_writes``
          / ``MemoryService``）能稳定捕获并打点。

        流程图::

            进入 (operation, *args, **kwargs)
                │
                ▼
            绑定 call_log (operation, arg_count, kwarg_keys,
                            max_concurrent_writes)
            INFO: "memory backend call started"
                │
                ▼
            method = getattr(self.memory_client, operation)
            (懒构造：首次访问 memory_client 时
             从 config 构建 mem0 Memory 实例)
                │
                ▼
            ┌── 临界区 ─────────────────────────────────┐
            │  with self._call_capacity,                 │
            │       _mem0_inline_threadpool():           │
            │      result = method(*args, **kwargs)      │
            │    ├─ _call_capacity.acquire()             │
            │    │    超并发预算 → 阻塞             │
            │    ├─ mem0.concurrent 临时替换为内联执行器 │
            │    │    (深度计数管理嵌套场景)             │
            │    ├─ method(...)                          │
            │    └─ finally 释放信号量 + 恢复原 concurrent│
            └───────────────────────┬─────────────────┘
                                │
                ├─ 正常返回
                │     call_log.bind(result_summary).info(
                │         "memory backend call completed")
                │     return result
                │
                └─ 异常
                      call_log.bind(error_type).warning(
                          "memory backend call failed")
                      raise RuntimeError(
                          f"mem0 library {operation} failed: {exc}"
                      ) from exc

        设计取舍：
        - 两把信号量与各自的配置项同源；
          ``add`` / ``search`` / ``update`` / ``delete`` 共享同一个信号量，
          因为 mem0 + Milvus 是单一资源池，分桶会让某个动作独自打爆。
        - ``_mem0_inline_threadpool`` 走深度计数：允许 ``_call`` 在
          mem0 内部递归调用其他 mem0 API 时不会被中间层恢复原 concurrent
          导致 worker 线程突现。
        """
        return self._invoke(self.memory_client, operation, *args, **kwargs)

    def _invoke(self, client: Any, operation: str, *args: Any, **kwargs: Any) -> Any:
        """在指定客户端上执行一次后端调用。

        镜像集合的读走这里：主集合与镜像集合用同一套并发预算与线程池内联策略，
        打分也出自同一个引擎，跨集合的分数才在同一个量纲上（ADR-0003）。
        """

        call_log = logger.bind(
            operation=operation,
            arg_count=len(args),
            kwarg_keys=sorted(str(key) for key in kwargs),
            max_concurrent_writes=self.max_concurrent_writes,
            max_concurrent_reads=self.max_concurrent_reads,
        )
        call_log.info("memory backend call started")
        last_exc: Exception | None = None
        for attempt, delay in enumerate((*_MILVUS_CONNECT_RETRY_DELAYS, None)):
            try:
                method = getattr(client, operation)
                with self._capacity_for(operation), _mem0_inline_threadpool():
                    result = method(*args, **kwargs)
                call_log.bind(**self._result_summary(result)).info("memory backend call completed")
                return result
            except Exception as exc:
                last_exc = exc
                if delay is None or not _is_milvus_connect_failure(exc):
                    # Milvus 路径不重试时，再看是不是上游 LLM 5xx。
                    if not _is_llm_server_error(exc):
                        call_log.bind(
                            error_type=type(exc).__name__,
                            error_message=str(exc)[:200],
                        ).warning("memory backend call failed")
                        raise RuntimeError(f"mem0 library {operation} failed: {exc}") from exc
                    # LLM 5xx 走自己的退避序列（更长：上游恢复可能要几十秒）。
                    llm_exc = exc
                    for llm_attempt, llm_delay in enumerate(
                        (*_LLM_SERVER_ERROR_RETRY_DELAYS, None)
                    ):
                        if llm_delay is None:
                            break
                        call_log.bind(
                            error_type=type(exc).__name__,
                            error_message=str(exc)[:200],
                            retry_count=llm_attempt,
                            delay_seconds=llm_delay,
                        ).warning("memory backend call hit upstream LLM 5xx; retrying")
                        time.sleep(llm_delay)
                        try:
                            method = getattr(client, operation)
                            with self._capacity_for(operation), _mem0_inline_threadpool():
                                result = method(*args, **kwargs)
                            call_log.bind(**self._result_summary(result)).info(
                                "memory backend call completed"
                            )
                            return result
                        except Exception as retry_exc:
                            if not _is_llm_server_error(retry_exc):
                                call_log.bind(
                                    error_type=type(retry_exc).__name__,
                                    error_message=str(retry_exc)[:200],
                                ).warning("memory backend call failed")
                                raise RuntimeError(
                                    f"mem0 library {operation} failed: {retry_exc}"
                                ) from retry_exc
                            llm_exc = retry_exc
                    call_log.bind(
                        error_type=type(llm_exc).__name__,
                        error_message=str(llm_exc)[:200],
                    ).warning("memory backend call failed after LLM retries exhausted")
                    raise RuntimeError(f"mem0 library {operation} failed: {llm_exc}") from llm_exc
                call_log.bind(
                    error_type=type(exc).__name__,
                    error_message=str(exc)[:200],
                    retry_count=attempt,
                    delay_seconds=delay,
                ).warning("memory backend call hit Milvus connect failure; retrying")
                time.sleep(delay)
        # 退避序列跑完仍失败：上面最后一次 delay=None 的分支已经 raise，
        # 走到这里只可能是 delays 为空（构造期被改空），按失败上抛。
        raise RuntimeError(f"mem0 library {operation} failed: {last_exc}") from last_exc

    def _capacity_for(self, operation: str) -> BoundedSemaphore:
        """按操作类型取并发预算：读用自己的额度，不被写积压堵住。"""
        if operation in _READ_OPERATIONS:
            return self._read_capacity
        return self._call_capacity

    @staticmethod
    def _result_summary(result: Any) -> dict[str, Any]:
        """生成后端返回值摘要，避免日志写入记忆正文或完整返回对象。"""

        if isinstance(result, dict):
            raw_results = result.get("results", result.get("memories"))
            if isinstance(raw_results, list):
                return {"result_type": "dict", "result_count": len(raw_results)}
            if {"id", "memory"} <= result.keys():
                return {"result_type": "dict", "result_count": 1}
            return {"result_type": "dict", "result_count": None}
        if isinstance(result, list):
            return {"result_type": "list", "result_count": len(result)}
        return {"result_type": type(result).__name__, "result_count": None}

    def _limit_kwargs(self, operation: str, limit: int) -> dict[str, int]:
        method = getattr(self.memory_client, operation)
        try:
            parameters = signature(method).parameters
        except (TypeError, ValueError):
            return {"limit": limit}
        if "limit" in parameters:
            return {"limit": limit}
        if "top_k" in parameters:
            return {"top_k": limit}
        return {"limit": limit}

    def _write_lock_for(self, key: str) -> Lock:
        """取写锁：同一 key 的写操作串行，不同 key 尽量并行。"""
        return self._write_locks[hash(key) % _WRITE_LOCK_STRIPES]

    def _scope_kwargs(
        self,
        operation: str,
        *,
        user_id: str,
        memory_scope_id: str,
        extra_filters: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """构造 mem0 的作用域参数。

        ``extra_filters`` 是**准入条件**（ADR-0022）：顶层标量等值，必须
        拼进 mem0 的 ``filters``，才能在 ANN 检索之前生效。

        mem0 的 ``_create_filter`` 只认顶层标量等值（字符串 / 数字 / 布尔），
        嵌套结构拼不进去 —— 所以授权标签必须扁平化落库。

        作用域键（``user_id`` / ``agent_id``）**总是**进 ``filters``：
        当前 mem0 的 ``search`` 明确要求 ``filters`` 至少含其中一个实体 ID
        （``filters must contain at least one of: user_id, agent_id, run_id``），
        缺了就抛 ValueError。准入条件也不能覆盖它们 —— 覆盖了就等于把
        作用域改成别人的。
        """
        method = getattr(self.memory_client, operation)
        try:
            parameter_names = frozenset(signature(method).parameters)
        except (TypeError, ValueError):
            parameter_names = frozenset()
        extra = dict(extra_filters or {})
        # 作用域键固定为 user_id / agent_id；准入条件不能覆盖它们。
        for key in ("user_id", "agent_id"):
            extra.pop(key, None)
        scope_filters: dict[str, Any] = {"user_id": user_id, "agent_id": memory_scope_id}
        supports_top_level_scope = {"user_id", "agent_id"} <= parameter_names
        if supports_top_level_scope and not extra:
            # 无准入条件时保持原样（filters=None）—— 不改变既有调用形状。
            return {
                "user_id": user_id,
                "agent_id": memory_scope_id,
                "filters": None,
            }
        if supports_top_level_scope:
            # 旧签名：作用域走顶层参数，准入条件进 filters。
            # 作用域键**同时**留在 filters 里：mem0 的 search 要求 filters
            # 至少含一个实体 ID，作用域键多一份不改变过滤语义（等值条件）。
            return {
                "user_id": user_id,
                "agent_id": memory_scope_id,
                "filters": {**scope_filters, **extra},
            }
        return {
            "filters": {**scope_filters, **extra},
        }

    def _show_expired_kwargs(self, operation: str) -> dict[str, Any]:
        """列出时带上已过期记录（引擎支持该参数时）。

        mem0 的 ``get_all`` 默认隐藏过期行。删除与擦除复核必须看得见它们：
        看不见就列不出来、删不掉，擦除却报「已完成」—— 记忆活得越久越擦不掉，
        与保留策略的方向正好相反。引擎版本不支持该参数时不传。
        """
        method = getattr(self.memory_client, operation)
        try:
            parameters = signature(method).parameters
        except (TypeError, ValueError):
            return {}
        return {"show_expired": True} if "show_expired" in parameters else {}

    @staticmethod
    def _results(result: object) -> list[dict[str, Any]]:
        if isinstance(result, dict):
            # 默认值不能给 []：给了它，raw_results 永远是 list，下面那条
            # 「单条 {"id","memory"}」的分支就永远走不到（死分支）。这里与
            # _result_summary 取值方式保持一致。
            raw_results = result.get("results", result.get("memories"))
            if isinstance(raw_results, list):
                return [dict(item) for item in raw_results if isinstance(item, dict)]
            if {"id", "memory"} <= result.keys():
                return [dict(result)]
        if isinstance(result, list):
            return [dict(item) for item in result if isinstance(item, dict)]
        return []

    @staticmethod
    def _is_backend_memory_id(memory_id: str) -> bool:
        return bool(memory_id) and not memory_id.startswith("local-p0:")


class _InlineThreadPoolExecutor:
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        _ = args
        _ = kwargs

    def __enter__(self) -> _InlineThreadPoolExecutor:
        return self

    def __exit__(self, *args: Any) -> None:
        _ = args

    def submit(
        self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any
    ) -> concurrent.futures.Future[Any]:
        future: concurrent.futures.Future[Any] = concurrent.futures.Future()
        try:
            future.set_result(fn(*args, **kwargs))
        except BaseException as exc:
            future.set_exception(exc)
        return future


class _Mem0FuturesProxy:
    def __init__(self, original_futures: Any) -> None:
        self._original_futures = original_futures
        self.ThreadPoolExecutor = _InlineThreadPoolExecutor

    def __getattr__(self, name: str) -> Any:
        return getattr(self._original_futures, name)


class _Mem0ConcurrentProxy:
    def __init__(self, original_concurrent: Any) -> None:
        self._original_concurrent = original_concurrent
        self.futures = _Mem0FuturesProxy(original_concurrent.futures)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._original_concurrent, name)


_mem0_inline_threadpool_lock = RLock()
_mem0_inline_threadpool_depth = 0
_mem0_inline_threadpool_original: Any | None = None


@contextmanager
def _mem0_inline_threadpool() -> Any:
    """在 ``_call`` 期间把 mem0 的全局 ``concurrent`` 替换为内联执行器。

    mem0 内部在 ``add`` 等热路径上会用 ``concurrent.futures.ThreadPoolExecutor``
    起 worker；thinkback 已经维护了自己的 L3 executor，再额外启线程会：
    - 拉长 mem0 调用的端到端延迟（线程切换 + 队列调度）。
    - 在 mem0 卡顿时让 worker 线程持续占用，导致 SIGTERM 时进程无法及时退出。

    这里通过临时 monkey-patch 让 mem0 的 ``submit`` 调用改为在调用线程里同步
    执行，从而避免上述问题。深度计数用于支持嵌套场景：外层 ``_call`` 结束后
    才真正恢复原始 ``concurrent``，避免相互覆盖。

    注意：mem0 未安装时直接 yield，调用方仍能在没有 mem0 的测试环境跑通。
    """

    global _mem0_inline_threadpool_depth, _mem0_inline_threadpool_original
    try:
        import mem0.memory.main as mem0_main
    except ImportError:
        logger.debug("mem0 inline threadpool skipped: mem0 not installed")
        yield
        return

    with _mem0_inline_threadpool_lock:
        if _mem0_inline_threadpool_depth == 0:
            _mem0_inline_threadpool_original = mem0_main.concurrent
            mem0_main.concurrent = _Mem0ConcurrentProxy(mem0_main.concurrent)
            logger.debug("mem0 inline threadpool activated")
        _mem0_inline_threadpool_depth += 1
    try:
        yield
    finally:
        with _mem0_inline_threadpool_lock:
            _mem0_inline_threadpool_depth -= 1
            if _mem0_inline_threadpool_depth == 0:
                mem0_main.concurrent = _mem0_inline_threadpool_original
                _mem0_inline_threadpool_original = None
                logger.debug("mem0 inline threadpool restored")
