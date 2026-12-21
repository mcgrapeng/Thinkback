"""mem0 的家目录依赖必须在测试期被切走。

mem0 在**导入时**就 ``os.makedirs("~/.mem0", exist_ok=True)``
（``mem0/memory/setup.py:12``，经 ``mem0.memory.telemetry`` 传导）。后果：

- 沙箱 / 容器把家目录挡在可写树之外时，``makedirs`` 连 ``stat`` 都做不到 ——
  ``exist_ok=True`` 只吞「已存在」，吞不掉「stat 不到」，于是抛
  ``FileExistsError: [Errno 17] File exists: '~/.mem0'``。
- 这个异常发生在 **import 期**，不是用例期：任何 ``import mem0`` 的模块
  （``thinkback.memory.backends.mem0_library``、
  ``thinkback.memory.embeddings``）一旦被 import，整批用例当场炸掉。
  实测 ``tests/unit/test_memory_backends.py`` 有 32 条用例因此失败。

``MEM0_DIR`` 是 mem0 官方留给这个场景的开关：mem0 自己读它来决定配置目录。
把它指向仓库内可写目录即可完全绕开家目录。

所以这里钉三条约定：

1. ``tests/conftest.py`` 设了 ``MEM0_DIR`` 兜底，且落点是仓库内可写路径。
2. 兜底用 ``setdefault`` —— 外部已经设了 ``MEM0_DIR`` 时不覆盖
   （CI / 运维可能自己指到别处）。
3. 这个兜底**不碰** Thinkback 自己的 history db 路径：
   ``MEM0_HISTORY_DB_PATH`` 仍是 ``.mem0/history.db``，
   ``MEM0_DIR`` 只是 mem0 的 telemetry 配置目录。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFTEST = REPO_ROOT / "tests" / "conftest.py"


def _conftest_source() -> str:
    return CONFTEST.read_text(encoding="utf-8")


def test_the_conftest_redirects_the_mem0_home_directory() -> None:
    """兜底必须存在，且落点是仓库内的可写目录。"""
    source = _conftest_source()
    assert 'os.environ.setdefault("MEM0_DIR"' in source, (
        "tests/conftest.py 必须用 setdefault 设 MEM0_DIR 兜底 —— "
        "mem0 在 import 期就会 makedirs('~/.mem0')，家目录不可写时整批用例炸掉"
    )
    assert '".mem0"' in source, "MEM0_DIR 兜底应落在仓库内的 .mem0/（已被 .gitignore 忽略）"


def test_the_fallback_does_not_override_an_explicit_setting() -> None:
    """外部已设 MEM0_DIR 时不得覆盖。"""
    source = _conftest_source()
    assert "os.environ.setdefault(" in source, "必须用 setdefault，不能直接赋值"
    assert 'os.environ["MEM0_DIR"]' not in source, "直接赋值会覆盖外部显式设置"


def test_the_fallback_does_not_change_the_history_database_path() -> None:
    """MEM0_DIR 只管 mem0 的 telemetry 目录，不动 Thinkback 的 history db。"""
    from thinkback.infra.config import Settings

    default = Settings.model_fields["mem0_history_db_path"].default
    assert default == ".mem0/history.db", (
        f"history db 路径约定被改了：{default!r} —— MEM0_DIR 兜底不该、也不需要动它"
    )
    # MEM0_DIR 不是 Settings 字段：它不该被当成服务配置读进 Settings。
    field_names = {name.upper() for name in Settings.model_fields}
    assert "MEM0_DIR" not in field_names, "MEM0_DIR 是 mem0 的工具链变量，不该是 Settings 字段"


def test_the_repo_local_mem0_directory_is_gitignored() -> None:
    """兜底落点不能进版本库 —— 里面是运行时状态。"""
    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert ".mem0/" in gitignore, ".mem0/ 必须被 .gitignore 忽略（它是运行时状态）"
    assert not (REPO_ROOT / ".mem0" / ".gitignore").exists()


def test_importing_mem0_does_not_touch_the_home_directory() -> None:
    """真跑一次：import mem0 之后，家目录不应被 makedirs。

    这是本文件的存在理由 —— 前面的断言都是读源码文本，只有这条真的执行。
    """
    home = Path(os.path.expanduser("~"))

    # 家目录可能被沙箱挡在可读树之外 —— 探针本身不能因此炸掉：
    # 探不出来就当作「探不到」，两种情况都说明 import 没去动它。
    def _exists() -> bool | None:
        try:
            return (home / ".mem0").exists()
        except OSError:
            return None

    before = _exists()
    try:
        import mem0.memory.setup  # noqa: F401
    except FileExistsError as exc:  # pragma: no cover - 正是要防的那件事
        pytest.fail(f"import mem0 仍然会碰家目录：{exc}")
    after = _exists()
    assert before == after, "import mem0 改变了家目录状态 —— MEM0_DIR 兜底没生效"
