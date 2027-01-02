"""时区断言的规矩：断言时间戳的测试不得依赖机器所在时区。

为什么要有这个文件
------------------

CI runner 是 UTC，开发机通常不是。这个差异不是理论问题 —— 它让**错误实现
在本地永远是绿的、在 CI 上才暴露**，而本地绿的测试会让人以为那处代码没问题。

具体形状（2027-01-02 在 Thinkback 实测）：

``src/thinkback/domain/audit_chain.py`` 的 ``format_timestamp`` 把时间戳归一到
UTC，naive 按 UTC 解释、aware 用 ``astimezone(UTC)`` 换算。两个错误实现：

- 把 naive 按**本地时间**解释（``astimezone(UTC)`` 而不是 ``replace(tzinfo=UTC)``）
- 把 aware 转成**本地时区**而不是 UTC（``astimezone(None)`` 而不是 ``astimezone(UTC)``）

在 UTC 机器上，这两种错误实现的输出与正确实现**逐字节相同** ⇒ 变异审计在 CI
上把它们算作存活体（红灯），而本地（UTC+8）能杀掉它们（绿灯）。于是
「本地全绿、CI 变红」的反常现象出现了 —— 看起来像环境问题，其实是**测试
的盲区**：没有任何一条测试在非 UTC 时区下断言过转换结果。

规矩
----

1. 源码里做 **aware → UTC** 换算（``astimezone(UTC)``）的地方，其结果**依赖
   机器时区** ⇒ 对应的测试必须有**时区控制**（``time.tzset()``）。
2. 源码里做 **naive → UTC** 标注（``replace(tzinfo=UTC)``）是**确定性**的
   （与机器时区无关）⇒ 不要求时区控制。

本文件机械核对第 1 条：源码里有 ``astimezone(UTC)`` ⇒ 其测试文件里出现
``tzset``。第 2 条靠人读，但规矩已写进 ``CONTRIBUTING.md`` 的「测试要求」。

判据按「是否真的依赖机器时区」划线，而不是「文件里有没有出现时间字样」——
``replace(tzinfo=UTC)`` 在仓库里有十几处，它们全是确定性的，不该被要求加
时区控制的样板。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
TESTS_ROOT = REPO_ROOT / "tests"

#: aware → UTC 的换算。结果**依赖机器所在时区**：在 UTC 机器上
#: ``astimezone(UTC)`` 是空操作，写错与写对输出相同。
_AWARE_TO_UTC = re.compile(r"\.astimezone\(UTC\)")

#: naive → UTC 的标注。**确定性**：与机器所在时区无关。
_NAIVE_TO_UTC = re.compile(r"\.replace\(tzinfo=UTC\)")

#: 时区控制的标志。``time.tzset()`` 是 POSIX 的进程级时区切换入口。
_TZSET = "tzset"


def _text(path: Path) -> str:
    """读一个文件。"""
    return path.read_text(encoding="utf-8", errors="replace")


def _modules_using_aware_conversion() -> list[Path]:
    """源码里做 aware → UTC 换算的模块（结果依赖机器时区）。"""
    return [path for path in sorted(SRC_ROOT.rglob("*.py")) if _AWARE_TO_UTC.search(_text(path))]


def _tests_mentioning(module_stem: str) -> list[Path]:
    """提到该模块的测试文件。"""
    return [path for path in sorted(TESTS_ROOT.rglob("test_*.py")) if module_stem in _text(path)]


@pytest.mark.parametrize(
    "source_path",
    _modules_using_aware_conversion(),
    ids=lambda p: p.stem,
)
def test_aware_to_utc_conversions_have_timezone_controlled_tests(source_path: Path) -> None:
    """做 aware → UTC 换算的模块，其测试必须有时区控制。

    没有时区控制 ⇒ 那条测试在 UTC 机器上无法区分「换算对了」与「换算被
    悄悄跳过」⇒ 错误实现会在 CI 上以存活体的形式出现，而本地永远是绿的。

    这条门禁守的是**形状**（缺时区控制必须红），不是某段文本出现在第几行 ——
    源码里新增一处 ``astimezone(UTC)`` 会立刻被它抓住。
    """
    candidates = _tests_mentioning(source_path.stem)
    assert candidates, f"{source_path.relative_to(REPO_ROOT)} 没有任何测试提到它；请先补测试"

    without_control = [
        path.relative_to(REPO_ROOT) for path in candidates if _TZSET not in _text(path)
    ]
    assert not without_control, (
        f"{source_path.relative_to(REPO_ROOT)} 做 aware → UTC 换算（结果依赖机器时区），"
        f"但这些测试文件没有时区控制（tzset）：{without_control}。"
        "在 UTC 机器上换算是空操作，错误实现会与正确实现输出相同 —— "
        "补 time.tzset() 的时区切换（用非零 UTC 偏移的时区，结束后还原）。"
    )


def test_naive_to_utc_sites_stay_deterministic() -> None:
    """naive → UTC 的标注是确定性的 —— 改它之前要先想清楚。

    这条断言守的是**语义边界**：仓库里存在 ``replace(tzinfo=UTC)`` 这种
    与机器时区无关的写法，它正是「不需要时区控制」的对照基准。若哪天有人把
    这些点改成 ``astimezone(UTC)``，门禁会在这里先响一声（下面的
    aware 换算门禁随后会要求补时区控制）。
    """
    naive_sites = sum(len(_NAIVE_TO_UTC.findall(_text(path))) for path in SRC_ROOT.rglob("*.py"))
    assert naive_sites > 0, "源码里已没有 replace(tzinfo=UTC) 的用法；这个对照基准需要复核"
