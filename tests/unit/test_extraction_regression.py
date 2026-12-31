"""确定性抽取回归集（进 ``make check``，规格 §2.3 第 2 步）。

**这个文件测的是 Thinkback 自己的抽取链路**，不是 LLM 的能力：
固定语料 + stub LLM ⇒ 每次结果逐字节相同。LLM 侧的质量由真实栈抽样层负责。

为什么它必须**快且稳**：它是回归的**早期信号**。B5 第 1 步（rerank）与
第 3 步（own 抽取切默认）都会动抽取与召回质量 —— 有了这个集，「质量有没有
掉」是秒级可判的，而不是「跑一轮真实栈看看」。

地板在 ``tests/eval/extraction_floor.json``（由 ``check_extraction_floor.py``
守）。这里断言的是**每个用例的具体行为**（比指标更细：指标掉了能知道是哪类
失败），地板脚本守的是**汇总指标**。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNNER_PATH = REPO_ROOT / "tests" / "eval" / "extraction_regression.py"


def _load_runner() -> ModuleType:
    spec = importlib.util.spec_from_file_location("extraction_regression", RUNNER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def runner() -> ModuleType:
    return _load_runner()


def _cases(runner: ModuleType) -> list[dict[str, Any]]:
    return runner.load_cases()


def test_the_regression_set_is_not_empty(runner: ModuleType) -> None:
    """空的回归集 = 没有回归集。门禁必须先确认它有内容。"""

    cases = _cases(runner)
    assert len(cases) >= 10
    ids = [str(case.get("id")) for case in cases]
    assert len(set(ids)) == len(ids), "用例 id 必须唯一，否则基线对不上"


@pytest.mark.parametrize("case_index", range(10))
def test_each_extraction_case_behaves_as_specified(runner: ModuleType, case_index: int) -> None:
    """每个用例的具体行为（宽容解析的每一类分支都被钉住）。"""

    cases = _cases(runner)
    if case_index >= len(cases):
        pytest.skip("用例集比参数化列表短")
    case = cases[case_index]
    result = runner.run_case(case)
    failures = runner.evaluate_case(case, result)
    assert not failures, "\n".join(failures)


def test_the_whole_regression_set_passes(runner: ModuleType) -> None:
    """整套用例一次跑完（比逐个跑更快，且能给出汇总）。"""

    metrics, failures = runner.run_regression()
    assert not failures, "\n".join(failures)
    assert metrics.total_cases >= 10
    assert metrics.candidate_match_rate == 1.0
    assert metrics.chinese_retention_rate == 1.0
    assert metrics.role_filter_rate == 1.0


def test_the_regression_set_is_deterministic(runner: ModuleType) -> None:
    """同一份代码两次跑，指标逐项相同。

    **这条是回归集自己的门禁**：一个不稳定的回归集比没有更糟 ——
    它会让人开始习惯性重跑，而重跑会把真退化洗掉。
    """

    first, _ = runner.run_regression()
    second, _ = runner.run_regression()
    assert first.to_dict() == second.to_dict()


def test_the_floor_file_matches_the_measured_baseline(runner: ModuleType) -> None:
    """地板文件里记的实测基线要与当前实测一致（否则地板是过时的数字）。"""

    import json

    floor_path = REPO_ROOT / "tests" / "eval" / "extraction_floor.json"
    payload = json.loads(floor_path.read_text(encoding="utf-8"))
    measured = payload.get("measured_baseline")
    assert isinstance(measured, dict)
    metrics, _ = runner.run_regression()
    current = metrics.to_dict()
    for key in ("total_cases", "candidate_match_rate", "payload_parse_rate", "empty_rate"):
        assert measured.get(key) == current.get(key), (
            f"地板文件里的 {key} 基线（{measured.get(key)}）与实测（{current.get(key)}）不一致："
            "要么实现变了（要重测基线），要么地板文件过期了"
        )
