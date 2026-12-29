"""治理评测的**外部可复核性**契约。

背景（ADR-0034 §未决 / ADR-0035）：现有治理评测是「自证」—— 用例、基线、
runner 都在仓库里，第三方能跑，但**没法比对**：报告里嵌着 run_id、生成时间、
每条用例的耗时，每次跑都不一样。

本文件钉住三件事：

1. **规范形态逐字稳定** —— 同一份代码跑两次，规范产物必须逐字相同。
2. **参考产物是当前的** —— 仓库存的参考产物必须与现在跑出来的一致；
   不一致说明有人改了用例却没更新参考（这正是复核要发现的事）。
3. **复核入口的退出码可判定** —— 一致 0 / 不一致 1 / 输入错误 2。

为什么要有 2：只做 1 的话，参考产物会慢慢变成一个没人更新的摆设，
第三方比对时永远红着，反而比没有参考更糟。
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNNER = REPO_ROOT / "tests" / "script" / "run_self_contained_evaluation.py"
REFERENCE = REPO_ROOT / "tests" / "eval" / "reference_self_contained_canonical.json"


def _load_runner() -> Any:
    spec = importlib.util.spec_from_file_location("tb_self_contained_eval", RUNNER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclass 解析注解时会去 sys.modules 找模块 —— 必须先登记。
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def runner() -> Any:
    return _load_runner()


def _run(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(RUNNER), *args],
        capture_output=True,
        text=True,
        timeout=600,
        cwd=str(cwd or REPO_ROOT),
    )


def test_the_canonical_projection_drops_the_volatile_fields(runner: Any) -> None:
    """规范形态必须剥掉每次运行都不同的字段。

    这三个字段让人读的报告可追溯，但让逐字比对永远失败 —— 留着就没法复核。
    """
    report = {
        "report_type": "x",
        "run_id": "eval-20260101-000000-abcdef",
        "generated_at": "2026-01-01T00:00:00+00:00",
        "aggregate": {"total_pass_rate": 1.0},
        "results": [
            {
                "name": "case_a",
                "category": "主路径",
                "passed": True,
                "detail": "ok",
                "elapsed_ms": 1.23,
            }
        ],
    }

    canonical = runner.canonical_report(report)

    assert "run_id" not in canonical
    assert "generated_at" not in canonical
    assert "elapsed_ms" not in canonical["results"][0]
    # 实质内容一个都不能少
    assert canonical["results"][0]["name"] == "case_a"
    assert canonical["results"][0]["passed"] is True
    assert canonical["aggregate"] == {"total_pass_rate": 1.0}


def test_the_canonical_projection_masks_only_the_timestamp(runner: Any) -> None:
    """detail 里嵌的时刻要抹掉，但**别的内容不能一起抹**。

    「时间戳变了」与「内容变了」是两回事：前者不该让比对失败，后者必须失败。
    抹多了就等于「怎么都能过」，那这个复核就废了。
    """
    detail = "orig=2026-12-29 05:37:00.676928+00:00 updated=2026-12-29 05:37:00.688794+00:00"

    masked = runner.canonicalize_detail(detail)

    assert masked == "orig=<timestamp> updated=<timestamp>"
    # 内容词还在
    assert "orig=" in masked
    assert "updated=" in masked


def test_the_canonical_projection_keeps_non_timestamp_details_untouched(
    runner: Any,
) -> None:
    """不带时刻的 detail 必须原样保留。"""
    detail = "l3_texts=['User prefers to be called 小鹏']"

    assert runner.canonicalize_detail(detail) == detail


def test_two_runs_produce_byte_identical_canonical_output(tmp_path: Path) -> None:
    """同一份代码跑两次，规范产物必须逐字相同。

    这是「可复核」的地基：没有逐字稳定，第三方就没有可比对的基准。
    """
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"

    assert _run("--canonical-out", str(first)).returncode == 0
    assert _run("--canonical-out", str(second)).returncode == 0

    assert first.read_text(encoding="utf-8") == second.read_text(encoding="utf-8")


def test_the_committed_reference_matches_a_fresh_run(tmp_path: Path) -> None:
    """仓库存的参考产物必须与现在跑出来的一致。

    不一致意味着有人改了用例/行为却没更新参考 —— 这恰恰是第三方复核
    要能发现的事，所以这里必须红。
    """
    assert REFERENCE.exists(), f"参考产物缺失: {REFERENCE}"

    fresh = tmp_path / "fresh.json"
    result = _run("--canonical-out", str(fresh))
    assert result.returncode == 0, result.stderr[-2000:]

    assert fresh.read_text(encoding="utf-8") == REFERENCE.read_text(encoding="utf-8")


def test_the_committed_reference_covers_every_case_in_the_baseline() -> None:
    """参考产物必须覆盖基线钉住的每一条必有用例。

    基线钉的是「哪些用例必须存在」，参考产物钉的是「它们跑出什么结果」。
    少一条就是有人偷偷删了用例 —— 那会让通过率看起来更好。
    """
    baseline = json.loads(
        (REPO_ROOT / "tests" / "eval" / "baseline.json").read_text(encoding="utf-8")
    )
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))

    referenced = {row["name"] for row in reference["results"]}
    required = set(baseline["required_cases"])

    assert required <= referenced, f"参考产物缺少必有用例: {sorted(required - referenced)}"


def test_the_reference_reports_full_pass_and_all_eleven_categories() -> None:
    """参考产物自身必须通过基线的硬地板。

    存一份红的参考产物没有意义 —— 那是把失败固化下来。
    """
    baseline = json.loads(
        (REPO_ROOT / "tests" / "eval" / "baseline.json").read_text(encoding="utf-8")
    )
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    aggregate = reference["aggregate"]

    assert aggregate["total_pass_rate"] >= baseline["min_total_pass_rate"]
    by_category = aggregate["by_category"]
    for category, floor in baseline["min_pass_rate_by_category"].items():
        assert category in by_category, f"参考产物缺少类别: {category}"
        assert by_category[category]["pass_rate"] >= floor, (
            f"类别 {category} 通过率 {by_category[category]['pass_rate']} < 地板 {floor}"
        )


def test_the_reproduction_guide_agrees_with_the_reference() -> None:
    """第三方复核指南里的条数必须与参考产物一致。

    指南是给人读的，参考产物是机器读的 —— 两者对不上时，第三方会照着
    指南去找用例然后发现数不对，整份指南的可信度就没了。
    """
    guide = (REPO_ROOT / "docs" / "GOVERNANCE_BENCHMARK_REPRODUCIBILITY.md").read_text(
        encoding="utf-8"
    )
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    by_category = reference["aggregate"]["by_category"]

    for category, metrics in by_category.items():
        row = f"| {category} | {metrics['count']} |"
        assert row in guide, f"指南里 {category} 的条数与参考产物不一致（应为 {row}）"

    assert "用例的完整定义" in guide
    assert "退出码 0" in guide


def test_comparing_against_a_matching_reference_exits_zero(tmp_path: Path) -> None:
    """一致 → 退出码 0。"""
    reference = tmp_path / "reference.json"
    assert _run("--canonical-out", str(reference)).returncode == 0

    result = _run("--compare-canonical", str(reference))

    assert result.returncode == 0, result.stderr[-2000:]


def test_comparing_against_a_tampered_reference_exits_nonzero(tmp_path: Path) -> None:
    """参考被改坏 → 退出码非 0，且要**指出是哪条用例**。

    只说「不一致」不够：第三方要能立刻定位。这是门禁能红的证明。
    """
    reference = tmp_path / "reference.json"
    assert _run("--canonical-out", str(reference)).returncode == 0

    tampered = json.loads(reference.read_text(encoding="utf-8"))
    target = tampered["results"][0]["name"]
    tampered["results"][0]["passed"] = not tampered["results"][0]["passed"]
    tampered["results"][0]["detail"] = "TAMPERED"
    bad = tmp_path / "bad.json"
    bad.write_text(
        json.dumps(tampered, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    result = _run("--compare-canonical", str(bad))

    assert result.returncode == 1
    assert target in result.stderr


def test_comparing_against_a_missing_reference_exits_two(tmp_path: Path) -> None:
    """参考不存在 → 退出码 2（输入错误），不能是 0。"""
    result = _run("--compare-canonical", str(tmp_path / "nope.json"))

    assert result.returncode == 2


def test_the_evaluation_needs_no_real_stack_package(tmp_path: Path) -> None:
    """评测不得碰**真栈**：数据库 / 向量库 / LLM / ASGI 栈。

    这是「外部可复核」的成本前提：如果第三方要先起 Milvus + PG + LLM 才能跑，
    复核就很难做。

    2026-12-29 修正：旧版这条用例**什么都没拦住**。
      - 旧实现用 ``find_module`` 写 meta_path blocker。Python 3.12 移除了对
        ``find_module`` 的支持，导入器只查 ``find_spec`` —— 于是那个 blocker
        是个**空操作**。实测（venv 里跑，loguru/pydantic 都装着）：
        returncode=0，脚本照跑成功，断言 ``result.returncode == 0`` 恒成立。
      - 它还把 pydantic / loguru / sqlalchemy / httpx 列进 blocked，但评测链
        **真的需要**它们（schemas 要 pydantic、service 要 loguru、包 __init__
        的急切导入要 sqlalchemy/httpx）—— 旧断言是在给自己签一张假通行证。

    现在这条用例守的是**真栈**（mem0 / pymilvus / grpc / openai / fastapi /
    uvicorn / starlette …）—— 那些才是「第三方也要装」的重量级依赖。
    纯 Python 依赖（pydantic / loguru / sqlalchemy / httpx / asyncpg）由
    ADR-0035 的承诺收窄来覆盖，不再假装评测是「纯标准库」。

    为什么 asyncpg 不在名单里：评测跑的是 InMemoryMemoryRepository，全程不碰
    数据库；asyncpg 只是被 ``repositories/__init__.py`` 的**急切导入**
    （→ sqlalchemy → postgresql 方言）带进来的 —— 方言模块在 import 期就会
    探测驱动。拦住它等于要求评测不能用 sqlalchemy，而 sqlalchemy 是
    ``InMemoryMemoryRepository`` 所在包的依赖。真正该守的是「不连真库」，
    那由「评测不碰真栈」这条断言负责，不是靠拦驱动名。
    """
    blocked = {
        # 真栈：向量库 / 记忆引擎 / LLM
        "mem0",
        "pymilvus",
        "milvus",
        "openai",
        "grpc",
        # ASGI / web 栈
        "fastapi",
        "uvicorn",
        "starlette",
        "anyio",
        "orjson",
        "meteorjson",
    }
    blocker = f"""
import sys, runpy
BLOCKED = {blocked!r}


class Blocker:
    # Python 3.12 起导入器只查 find_spec —— find_module 的支持已被移除。
    # 旧实现只写 find_module，于是这个 blocker 从未生效。
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in BLOCKED:
            raise ImportError("blocked: " + name)
        return None

    def find_module(self, name, path=None):
        # 保留给 <3.12 的解释器（find_spec 缺失时回落到这里）。
        if name.split(".")[0] in BLOCKED:
            raise ImportError("blocked: " + name)
        return None


sys.meta_path.insert(0, Blocker())
sys.argv = ["run_self_contained_evaluation.py"]
sys.path.insert(0, "src")
runpy.run_path({str(RUNNER)!r}, run_name="__main__")
"""
    script = tmp_path / "blocked_runner.py"
    script.write_text(blocker, encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(script), "--output-dir", str(tmp_path / "reports")],
        capture_output=True,
        text=True,
        timeout=600,
        cwd=str(REPO_ROOT),
    )

    assert result.returncode == 0, result.stderr[-3000:]
    assert "通过率" in result.stdout
