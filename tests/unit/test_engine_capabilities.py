"""引擎能力声明与启动期校验（ADR-0016 第 2 步）。

这一层钉住三件事：

1. **能力声明是显式的**：后端说自己会什么，服务层按声明行动。声明缺失
   时保守降级（跳过回读校验、擦除档位封顶为「逻辑删除」），而不是因为
   「它有 get 方法」就当它什么都会。
2. **缺强制能力启动期硬失败**：缺 ``SCOPED_ERASE`` 的引擎无法兑现任何
   一档擦除承诺（ADR-0001）。这类问题必须**启动时**暴露 —— 运行到第一次
   擦除才发现，服务已经写进数据了。
3. **校验不针对单测替身**：``run_startup_tasks=False`` 是单测模式，替身
   不代表真实引擎，不该被强制声明能力。

第 3 条容易被当成「给测试开后门」，所以这里显式测它：生产路径会拦住缺
能力的引擎，单测路径不会。
"""

from __future__ import annotations

from typing import Any

import pytest

from thinkback.domain.engine import (
    REQUIRED_CAPABILITIES,
    EngineCapabilities,
    MissingCapabilityError,
    validate_required_capabilities,
)
from thinkback.memory.service import _backend_capabilities


class _DeclaringBackend:
    """按构造参数声明能力。"""

    def __init__(self, capabilities: EngineCapabilities) -> None:
        self.engine_capabilities = capabilities


class _NoDeclarationBackend:
    """完全不声明能力的老式后端。"""


class _BrokenDeclarationBackend:
    """声明读取会抛异常。"""

    @property
    def engine_capabilities(self) -> EngineCapabilities:
        raise RuntimeError("capability read failed")


class _WrongTypeDeclarationBackend:
    """声明类型不对。"""

    engine_capabilities = "not-a-flag"


# -- 能力读取的保守语义 -----------------------------------------------------


def test_backend_without_declaration_gets_no_capabilities() -> None:
    """没声明就是「无能力」，不是「什么都会」。

    保守方向很重要：384 处测试替身与老式后端都不声明能力，服务层必须
    按「缺能力」处理（跳过回读校验、擦除档位封顶），而不是从「它有 get
    方法」推出「它支持点查」。
    """
    assert _backend_capabilities(_NoDeclarationBackend()) == EngineCapabilities(0)


def test_backend_that_raises_while_declaring_gets_no_capabilities() -> None:
    """声明读不出来时按「没声明」处理，不让异常穿透到启动路径。"""
    assert _backend_capabilities(_BrokenDeclarationBackend()) == EngineCapabilities(0)


def test_backend_declaring_the_wrong_type_gets_no_capabilities() -> None:
    """类型不对时按「没声明」处理。"""
    assert _backend_capabilities(_WrongTypeDeclarationBackend()) == EngineCapabilities(0)


def test_backend_declaring_capabilities_keeps_them() -> None:
    """正常声明原样保留。"""
    declared = EngineCapabilities.RETAIN | EngineCapabilities.RECALL
    assert _backend_capabilities(_DeclaringBackend(declared)) == declared


def test_a_capability_property_is_accepted_without_calling_it() -> None:
    """属性与方法两种形态都要认。

    ``engine_capabilities`` 是 property（后端这么写），但测试替身可能写成
    普通属性或方法 —— 两种都要能读。
    """

    class _MethodBackend:
        def engine_capabilities(self) -> EngineCapabilities:
            return EngineCapabilities.RECALL

    assert _backend_capabilities(_MethodBackend()) == EngineCapabilities.RECALL


# -- 启动期校验 -------------------------------------------------------------


def test_missing_capabilities_raise_at_startup() -> None:
    """缺强制能力 → 抛 ``MissingCapabilityError``。"""
    with pytest.raises(MissingCapabilityError) as excinfo:
        validate_required_capabilities("fake", EngineCapabilities(0))

    assert excinfo.value.engine_id == "fake"
    assert excinfo.value.missing == REQUIRED_CAPABILITIES


def test_missing_capability_error_names_what_is_missing() -> None:
    """错误信息要能直接指向运维动作：缺哪个能力。"""
    with pytest.raises(MissingCapabilityError) as excinfo:
        validate_required_capabilities("fake", EngineCapabilities.RETAIN)

    message = str(excinfo.value)
    assert "RECALL" in message
    assert "SCOPED_ERASE" in message
    assert "RETAIN" not in message  # 已具备的不该列出来


def test_all_required_capabilities_pass_validation() -> None:
    """能力齐全 → 不抛。"""
    validate_required_capabilities("mem0", REQUIRED_CAPABILITIES)


def test_extra_capabilities_do_not_fail_validation() -> None:
    """多声明可选能力不影响校验。"""
    validate_required_capabilities(
        "mem0",
        REQUIRED_CAPABILITIES
        | EngineCapabilities.HISTORY_PURGE
        | EngineCapabilities.NATIVE_REFLECT
        | EngineCapabilities.TEMPORAL_QUERY,
    )


def test_required_capabilities_are_exactly_the_three_that_matter() -> None:
    """强制能力就是那三项：写入、检索、删除。

    判据是「没有它，Thinkback 对外声明的契约里有任何一项无法兑现」。
    点查、列举、分数分解都是可选的（缺了有降级路径），历史清理也是可选的
    （缺了擦除档位封顶为「逻辑删除」）。
    """
    assert REQUIRED_CAPABILITIES == (
        EngineCapabilities.RETAIN | EngineCapabilities.RECALL | EngineCapabilities.SCOPED_ERASE
    )


# -- fake 后端的能力声明 ----------------------------------------------------


def test_fake_backend_does_not_claim_history_purge() -> None:
    """fake 没有引擎侧历史表，不能声明 ``HISTORY_PURGE``。

    声明了就会让擦除审计写出假的「已清干净」—— fake 的
    ``purge_history`` 返回 ``supported=False``，它自己都说了不支持。
    """
    from thinkback.memory.backends import FakeMemoryBackend

    caps = FakeMemoryBackend().engine_capabilities

    assert EngineCapabilities.HISTORY_PURGE not in caps
    assert EngineCapabilities.RETAIN in caps
    assert EngineCapabilities.RECALL in caps
    assert EngineCapabilities.SCOPED_ERASE in caps


def test_fake_backend_declares_point_lookup() -> None:
    """fake 有 ``get``，所以声明 ``POINT_LOOKUP``。

    这一条影响回读校验：声明了才做校验，不声明就跳过。fake 支持点查，
    声明如实才能让回读校验在测试里真的跑起来。
    """
    from thinkback.memory.backends import FakeMemoryBackend

    assert EngineCapabilities.POINT_LOOKUP in FakeMemoryBackend().engine_capabilities


def test_real_mem0_backend_declares_the_full_capability_set() -> None:
    """真实后端声明完整能力集（mem0 什么都能做）。

    这一条是「声明与实现一致」的守卫：mem0 后端有 ``get`` / ``get_all`` /
    ``delete_many`` / ``purge_history`` / ``infer=False``，不声明就是漏报。
    """
    from thinkback.memory.backends.mem0_adapter import Mem0EngineAdapter

    class _Backend:
        def add(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
            return []

    caps = Mem0EngineAdapter(_Backend()).capabilities  # type: ignore[arg-type]

    for capability in (
        EngineCapabilities.RETAIN,
        EngineCapabilities.RECALL,
        EngineCapabilities.POINT_LOOKUP,
        EngineCapabilities.BULK_LIST,
        EngineCapabilities.SCOPED_ERASE,
        EngineCapabilities.HISTORY_PURGE,
        EngineCapabilities.CALLER_EXTRACTION,
        EngineCapabilities.SCORE_BREAKDOWN,
        EngineCapabilities.SOURCE_REF_LOOKUP,
        EngineCapabilities.RETRIEVE_FILTERS_BEFORE_TOPK,
    ):
        assert capability in caps, f"{capability} 未被声明"


def test_real_mem0_backend_declares_hybrid_keyword_search() -> None:
    """mem0 的 Milvus 后端有 BM25 分路（集合带 ``text`` + ``sparse`` 字段时）。

    ADR-0019 的向量库分档：Milvus 支持 BM25，所以 mem0 适配器要声明
    ``HYBRID_KEYWORD_SEARCH`` —— 中文垂类召回不该退化成纯语义。
    """
    from thinkback.memory.backends.mem0_adapter import Mem0EngineAdapter

    class _Backend:
        def add(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
            return []

    caps = Mem0EngineAdapter(_Backend()).capabilities  # type: ignore[arg-type]

    assert EngineCapabilities.HYBRID_KEYWORD_SEARCH in caps


def test_real_mem0_backend_declares_filters_before_topk() -> None:
    """mem0 声明「过滤条件能进 ANN 之前的检索查询」。

    依据：mem0 的 Milvus 后端 ``_create_filter`` 把 ``filters`` 拼成
    ``metadata["k"] == "v"`` 表达式，交给 ``client.search(filter=...)``
    —— 过滤发生在 ANN 检索**之前**，不是取回后裁剪（ADR-0022 §2）。
    """
    from thinkback.memory.backends.mem0_adapter import Mem0EngineAdapter

    class _Backend:
        def add(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
            return []

    caps = Mem0EngineAdapter(_Backend()).capabilities  # type: ignore[arg-type]

    assert EngineCapabilities.RETRIEVE_FILTERS_BEFORE_TOPK in caps


def test_fake_backend_declares_filters_before_topk() -> None:
    """fake 也在检索取 top-k **之前**过滤。

    fake 是本地 dict，完全可以做到 ANN 之前过滤 —— 做不到的是那些把
    top-k 先截断再过滤的实现。fake 若不声明，服务层在测试里就走不到
    「过滤进查询」那条路径，契约就测不到。
    """
    from thinkback.memory.backends import FakeMemoryBackend

    assert (
        EngineCapabilities.RETRIEVE_FILTERS_BEFORE_TOPK in FakeMemoryBackend().engine_capabilities
    )


def test_filters_before_topk_is_not_a_required_capability() -> None:
    """它**不是**强制能力。

    缺它意味着准入只能「取回后裁剪」—— 真实的后端差异，不是缺陷。
    强制它会把不支持的引擎全部挡在启动期，与 ADR-0016「缺可选能力走
    诚实降级」的原则冲突。
    """
    assert EngineCapabilities.RETRIEVE_FILTERS_BEFORE_TOPK not in REQUIRED_CAPABILITIES
