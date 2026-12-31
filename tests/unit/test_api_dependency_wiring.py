"""依赖装配（``api/dependencies.py``）的配置开关契约。

这里的每个开关都对应一条**降级路径**：关掉之后必须走「不调用该外部依赖」
的分支，而不是抛异常或静默按开启处理。

- ``memory_decay_enabled=false`` → 不构造清扫器。没有清扫器不是故障 ——
  「不遗忘」是合法策略（ADR 语义）。反过来若开关读错、清扫器照常跑，
  就会在没配置 LLM 的环境里去调 LLM。
- ``memory_l2_llm_enabled=false`` → L2 用拼接摘要，不构造 LLM 客户端。
  LLM 不可用时 L2 始终要有降级内容，召回链路不能空转。
- 共享后台线程池必须是**单例**：两个清扫器各建一个池 = 线程数翻倍，
  而 L2/L3 共用预算的前提就是同一个池。

这些分支此前只有「开着」的一侧被覆盖（88% 行覆盖，缺的正好是
「关掉」的那一半）。
"""

from __future__ import annotations

import pytest

from thinkback.api import dependencies
from thinkback.domain.admission import DefaultAdmissionLayer
from thinkback.infra.config import Settings


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "environment": "development",
        "memory_decay_enabled": False,
        "memory_l2_llm_enabled": False,
        "memory_l3_executor_workers": 2,
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def test_get_settings_returns_the_process_singleton() -> None:
    assert dependencies.get_settings() is dependencies.get_settings()


def test_decay_sweeper_is_not_built_when_decay_is_disabled() -> None:
    """遗忘是可选策略，关掉就不该构造清扫器。"""
    assert dependencies.build_decay_sweeper(_settings(), repository=object()) is None


def test_decay_sweeper_is_built_when_decay_is_enabled() -> None:
    sweeper = dependencies.build_decay_sweeper(
        _settings(memory_decay_enabled=True),
        repository=object(),
    )
    assert sweeper is not None


def test_l2_composer_is_not_built_when_llm_summary_is_disabled() -> None:
    """L2 走拼接降级，不构造 LLM 客户端。"""
    assert dependencies.get_l2_summary_composer(_settings()) is None


def test_shared_background_executor_is_a_singleton() -> None:
    """L2/L3/清扫共用一个池 —— 两个池意味着后台线程数翻倍。"""
    first = dependencies._build_shared_executor(_settings(memory_l3_executor_workers=3))
    second = dependencies._build_shared_executor(_settings(memory_l3_executor_workers=3))
    assert first is second
    first.shutdown(wait=False)


def test_reset_memory_service_clears_the_singleton() -> None:
    """lifespan 退出时必须清空单例 —— 否则下一轮生命周期复用已关闭的仓储。"""
    dependencies.reset_memory_service()
    assert dependencies._memory_service is None


# ── 召回准入层的生产接线（ADR-0022）─────────────────────────────────────
#
# 审核发现：``get_memory_service`` 构造 ``MemoryService`` 时**从不**传
# ``admission_layer``，于是 ``requester`` 在生产上是装饰字段 ——
# 调用方带上身份也没人过滤。这是 fail-open：
# ADR-0022 §4 要求「作用域过滤不能是可选参数」。
#
# 这里钉的是**装配决定**，不是整条生产链路（那要起 PG + Milvus）。
# 钉法：把构造过程的依赖替身掉，只看 ``MemoryService`` 收到的
# ``admission_layer`` 是不是按配置装上了。


class _RecordingMemoryService:
    """记录构造参数的 ``MemoryService`` 替身。"""

    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs


def _build_service_with_admission(monkeypatch: pytest.MonkeyPatch, enabled: bool) -> object:
    """按 ``memory_admission_enabled`` 跑一次真实装配，返回构造参数。

    准入开着时必须同时给可信身份源（ADR-0033 §1）—— 没有它请求者身份
    由调用方自报，准入层形同虚设。配置校验会拒绝那个组合，所以这里
    必须给全。
    """
    monkeypatch.setattr(dependencies, "_memory_service", None, raising=False)
    monkeypatch.setattr(dependencies, "SqlAlchemyMemoryRepository", lambda **_: object())
    monkeypatch.setattr(dependencies, "get_memory_backend", lambda _s: object())
    monkeypatch.setattr(dependencies, "get_memory_engine", lambda _backend, _s: object())
    monkeypatch.setattr(dependencies, "build_registry_provider", lambda _s: None)
    monkeypatch.setattr(dependencies, "get_l2_summary_composer", lambda _s: None)
    monkeypatch.setattr(dependencies, "build_decay_sweeper", lambda *_a, **_k: None)
    monkeypatch.setattr(dependencies, "MemoryService", _RecordingMemoryService)
    monkeypatch.setattr(
        dependencies,
        "settings",
        _settings(
            memory_admission_enabled=enabled,
            trusted_requester_header="X-Requester-Id",
            trusted_groups_header="X-Group-Ids",
        ),
    )
    return dependencies.get_memory_service()


def test_admission_layer_is_installed_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """``memory_admission_enabled=true`` ⇒ 装配时必须装上准入层。

    没装上的话，生产上 ``requester`` 只是个装饰字段：调用方带上身份
    也不会被过滤 —— 而那正是 ADR-0022 §4 禁止的 fail-open。
    """
    service = _build_service_with_admission(monkeypatch, enabled=True)

    assert isinstance(service.kwargs["admission_layer"], DefaultAdmissionLayer)


def test_admission_layer_is_absent_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """默认**不装**准入层（存量数据没有受众标签，打开会像「记忆全丢了」）。

    「没装」是显式安装的选择，不是遗漏 —— 所以默认关。
    """
    service = _build_service_with_admission(monkeypatch, enabled=False)

    assert service.kwargs["admission_layer"] is None


# ── 抽取权归属的生产接线（ADR-0038 第 3 步）────────────────────────────
#
# 切默认的落点是**装配层**：``Settings.memory_extraction_mode`` 默认 own，
# 装配时把 ``extraction_mode`` 与 ``own_extractor`` 一起交给服务层。
#
# 这里钉两件事：
# 1. own 模式下 ``own_extractor`` **必须**被装上 —— 服务层构造期会拒绝
#    「声明了 own 却没给抽取器」，但那只是最后一道防线；装配层漏装的话，
#    生产启动就会炸（而不是悄悄回退）。
# 2. mem0 模式下**不装**抽取器 —— 引擎自己抽，多装一个只是浪费。


def _build_service_with_extraction(monkeypatch: pytest.MonkeyPatch, mode: str) -> object:
    monkeypatch.setattr(dependencies, "_memory_service", None, raising=False)
    monkeypatch.setattr(dependencies, "SqlAlchemyMemoryRepository", lambda **_: object())
    monkeypatch.setattr(dependencies, "get_memory_backend", lambda _s: object())
    monkeypatch.setattr(dependencies, "get_memory_engine", lambda _backend, _s: object())
    monkeypatch.setattr(dependencies, "build_registry_provider", lambda _s: None)
    monkeypatch.setattr(dependencies, "get_l2_summary_composer", lambda _s: None)
    monkeypatch.setattr(dependencies, "build_decay_sweeper", lambda *_a, **_k: None)
    monkeypatch.setattr(dependencies, "MemoryService", _RecordingMemoryService)
    monkeypatch.setattr(
        dependencies,
        "settings",
        _settings(memory_extraction_mode=mode, memory_admission_enabled=False),
    )
    return dependencies.get_memory_service()


def test_own_extraction_is_wired_with_its_extractor(monkeypatch: pytest.MonkeyPatch) -> None:
    """own 模式 ⇒ 装配层同时给上 ``extraction_mode="own"`` 与抽取器。"""
    service = _build_service_with_extraction(monkeypatch, mode="own")

    assert service.kwargs["extraction_mode"] == "own"
    assert service.kwargs["own_extractor"] is not None


def test_the_rollback_path_wires_the_engine_extraction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """一键回退：``mem0`` 模式下不装抽取器，引擎自己抽。"""
    service = _build_service_with_extraction(monkeypatch, mode="mem0")

    assert service.kwargs["extraction_mode"] == "mem0"
    assert service.kwargs["own_extractor"] is None


def test_the_own_extractor_is_not_built_in_mem0_mode() -> None:
    """mem0 模式下工厂直接返回 None —— 不构造 LLM 客户端（没有用的外部依赖）。"""
    assert dependencies.get_own_extractor(_settings(memory_extraction_mode="mem0")) is None


def test_the_own_extractor_is_built_in_own_mode() -> None:
    """own 模式下工厂给出可调用的抽取入口。"""
    extractor = dependencies.get_own_extractor(_settings(memory_extraction_mode="own"))

    assert extractor is not None
    assert callable(extractor)


def test_the_own_extractor_parses_a_real_shaped_llm_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """生产工厂造出的抽取器能把 LLM 输出解析成事实（端到端，不打网络）。

    前面几条只钉「装没装上」，这条钉「**装上的是不是能用的**」——
    抽取器存在但解析不出东西，等于 own 模式下**每轮都抽不出事实**
    （静默的零抽取比报错更糟）。

    LLM 客户端用替身（不联网）：桩输出用回归集里同一套 JSON 形状。
    """
    captured: dict[str, str] = {}

    class _StubClient:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def complete(self, system: str, user: str) -> str:
            captured["system"] = system
            captured["user"] = user
            return '{"memory": [{"id": "1", "text": "用户的工艺节点是 28nm"}]}'

    monkeypatch.setattr(dependencies, "OpenAICompatibleLLMClient", _StubClient)
    extractor = dependencies.get_own_extractor(_settings(memory_extraction_mode="own"))
    assert extractor is not None

    result = extractor(
        [{"role": "user", "content": "我负责 28nm 工艺"}],
        "抽取事实",
    )

    assert result.candidates == ("用户的工艺节点是 28nm",)
    assert result.payload_parsed is True
    # LLM 调用确实带上��抽取指令与本轮内容。
    assert "抽取事实" in captured["user"]
    assert "我负责 28nm 工艺" in captured["user"]
