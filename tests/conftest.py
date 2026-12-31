import os
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from hypothesis import HealthCheck
from hypothesis import settings as hypothesis_settings

from thinkback.api import app as app_module
from thinkback.api import dependencies as dependencies_module
from thinkback.api import health as health_module
from thinkback.api import memory as memory_module
from thinkback.api.app import create_app
from thinkback.infra import config as config_module
from thinkback.infra import logging as logging_module
from thinkback.infra import readiness as readiness_module
from thinkback.infra.database import engine as engine_module

# hypothesis 的样例数与 deadline 在这里统一设，用例文件里不再各写一份。
#
# - ``deadline=None``：这些属性测试跑的是纯函数，但里面夹着槽位抽取的正则，
#   单次执行偶尔会超过 hypothesis 默认的 200ms 上限 —— 那不是被测代码变慢，
#   是 deadline 太紧，会变成随机 flaky。
# - 变异审计下样例数压到 20：每个变异体都要把选中的测试整套重跑一遍，
#   1000 个变异体 × 200 个样例 = 门禁跑几小时。20 个样例足以杀掉真变异体
#   —— 杀不掉的那些是「样例再多也杀不掉」的等价变异，本来就该登记为存活。
# - 变异审计下关掉 ``differing_executors`` 健康检查：mutmut 用多个 worker
#   并行跑同一批用例，同一个属性测试天然会在不同 worker 进程里各跑一遍。
#   这个检查防的是「同一个测试被不同执行器跑 → 回放不稳定」，指的是 flaky
#   测试；这里跑的是纯函数属性测试（round_sort_key 之类），没有共享状态，
#   并行执行不会让它变得不稳定。
hypothesis_settings.register_profile("thinkback", max_examples=100, deadline=None)
hypothesis_settings.register_profile(
    "thinkback-mutation",
    max_examples=20,
    deadline=None,
    suppress_health_check=[HealthCheck.differing_executors],
)
hypothesis_settings.load_profile(
    "thinkback-mutation" if os.environ.get("MUTANT_UNDER_TEST") else "thinkback"
)

# mem0 在**导入时**就会 `os.makedirs("~/.mem0", exist_ok=True)`
# （mem0/memory/setup.py:12，经 mem0.memory.telemetry 传导）。
# 有些沙箱/容器把家目录挡在可写树之外，于是 makedirs 无法 stat 该路径 ——
# `exist_ok=True` 只能吞掉「已存在」，吞不掉「stat 不到」，于是抛
# FileExistsError: [Errno 17] File exists: '~/.mem0'，
# 整批依赖 mem0 的用例在 import 期就炸掉。
#
# MEM0_DIR 是 mem0 官方留给这个场景的开关（mem0 自己读它来决定配置目录），
# 指向可写目录即可完全绕开家目录。
#
# 为什么放在 conftest 而不是 Makefile：受影响的不是某一个目标，而是**任何**
# 导入 mem0 的进程 —— 实测 tests/unit/test_memory_backends.py 有 32 条用例
# 因此失败。放 conftest 才能一次覆盖 test / test-order / mutation-audit /
# eval 等所有目标。
#
# 落点选仓库内的 .mem0/（已被 .gitignore 忽略）：同一台机器上多次运行共享
# 同一份 telemetry 状态，不会每次新建目录；且与 Thinkback 自己的
# ``mem0_history_db_path``（默认 .mem0/history.db）落在同一处，路径语义一致。
#
# 注意：这只改 mem0 的**telemetry 配置目录**（config.json / user id），
# 不改 Thinkback 的 history db 路径 —— 后者由 Settings 单独决定，
# 这里的 MEM0_HISTORY_DB_PATH 仍然是 .mem0/history.db。
os.environ.setdefault("MEM0_DIR", str(Path(__file__).resolve().parent.parent / ".mem0"))


@pytest.fixture(autouse=True)
def isolate_runtime_settings(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """把 Settings 与本机环境彻底隔离。

    这条夹具原来只清 6 个变量，而 ``Settings`` 有 65 个字段 —— 其余 59 个
    都能从本机 ``.env`` 泄漏进测试。实测后果：``MEMORY_L2_LLM_ENABLED=true``
    从本机 ``.env`` 进了测试，一条用例启动的 L3 后台线程在用例结束后仍然
    活着，真的向公网 LLM 端点发了请求（被
    ``test_offline_determinism_guard.py`` 抓到）。

    现在清掉**全部** ``Settings`` 字段对应的环境变量：测试拿到的是纯代码
    默认值，与本机 ``.env`` 无关，在任何机器上结果一致。

    例外：需要真实凭据的用例本来就不在 ``tests/unit`` 里（真实栈走
    ``tests/script/``），所以清空是安全的。
    """
    for name in config_module.Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    # ``raw_database_url`` 的别名（见 config.py 的 AliasChoices）。
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setitem(config_module.Settings.model_config, "env_file", None)
    config_module.get_settings.cache_clear()
    config_module.settings = config_module.get_settings()
    # L2 LLM 综合摘要**默认关**：代码默认是 True，开了之后
    # ``get_l2_summary_composer`` 会构造真实的 ``OpenAICompatibleLLMClient``，
    # L3 后台线程会在用例结束后真的向公网 LLM 端点发请求
    # （被 ``test_offline_determinism_guard.py`` 抓到）。
    # 需要 L2 LLM 路径的用例自己开（用 fake composer），不让默认开着。
    monkeypatch.setattr(config_module.settings, "memory_l2_llm_enabled", False)
    # 自建抽取（ADR-0038 第 3 步）**默认关**：代码默认是 own，开了之后
    # ``get_own_extractor`` 会构造真实的 ``OpenAICompatibleLLMClient``，
    # L3 写入路径会真的向公网 LLM 端点发请求（被
    # ``test_offline_determinism_guard.py`` 抓到）。
    # 与 L2 LLM 完全同构：单测不依赖真实 LLM，需要 own 路径的用例自己开
    # （用 fake extractor 或 monkeypatch 配置）。
    monkeypatch.setattr(config_module.settings, "memory_extraction_mode", "mem0")
    # disable embedded gRPC server in all HTTP tests to avoid port binding
    monkeypatch.setattr(config_module.settings, "grpc_enabled", False)
    monkeypatch.setattr(app_module, "settings", config_module.settings)
    monkeypatch.setattr(health_module, "settings", config_module.settings)
    monkeypatch.setattr(memory_module, "settings", config_module.settings)
    monkeypatch.setattr(dependencies_module, "settings", config_module.settings)
    monkeypatch.setattr(readiness_module, "settings", config_module.settings)
    monkeypatch.setattr(logging_module, "settings", config_module.settings)
    monkeypatch.setattr(engine_module, "settings", config_module.settings)


@pytest.fixture()
def client() -> Generator[TestClient, None, None]:
    # run_startup_tasks=False：单测不跑迁移、不建 Milvus 库、不做启动恢复，
    # 因此不依赖真实 PG / Milvus / LLM —— 同一份代码在任何机器上结果一致。
    with TestClient(create_app(run_startup_tasks=False)) as test_client:
        yield test_client
