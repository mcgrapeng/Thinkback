"""确定性抽取回归集（规格 §2.3 第 2 步，L1 层）。

**这个回归集测什么、不测什么**

测：**Thinkback 自己的抽取链路** —— 宽容解析（代码块 / 全角引号 / 换键名 /
逐条判定）、受信角色过滤、中文保留、空抽率口径。

不测：**LLM 的抽取能力**。那个由 L2 真实栈抽样层负责（手动/夜间跑）。
把两者混在一起会得到一个「慢、贵、每次结果都不同」的回归集 ——
而**不稳定**的回归集比没有更糟：它会让人开始习惯性重跑。

所以 L1 层是**确定性**的：固定语料 + stub LLM ⇒ 每次结果逐字节相同，
能进 ``make check``，秒级跑完。

**为什么回归集要存在**：B5 第 1 步要接 rerank、第 3 步要把 own 抽取切成
默认 —— 这两步都会动召回质量。没有这个集，改完只能靠「感觉好像没变」。
门槛是「own 不低于 mem0」这类**可比**的断言，而这个集提供可比的两侧。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from thinkback.memory.own_extraction import (
    OwnExtractionError,
    build_transcript,
    extract_with_own_llm,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CASES_PATH = REPO_ROOT / "tests" / "eval" / "extraction_cases.json"

#: 受信角色（与 profile 的 ``source_roles: ["user"]`` 一致）。
TRUSTED_ROLES = ("user",)


@dataclass(frozen=True)
class CaseResult:
    """一个用例的实测结果。"""

    case_id: str
    candidates: int
    dropped: int
    payload_parsed: bool
    candidate_texts: tuple[str, ...]
    transcript: str
    error: str = ""


def load_cases() -> list[dict[str, Any]]:
    payload = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    cases = payload.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError(f"extraction regression set is empty or malformed: {CASES_PATH}")
    return cases


def run_case(case: dict[str, Any]) -> CaseResult:
    """跑一个用例（stub LLM ⇒ 确定性）。"""

    messages = [
        {"role": str(m.get("role", "user")), "content": str(m.get("content", ""))}
        for m in case.get("messages", [])
    ]
    trusted = [m for m in messages if m["role"] in TRUSTED_ROLES]
    llm_output = str(case.get("llm_output", ""))

    def _complete(_system: str, _user: str) -> str:
        return llm_output

    transcript = build_transcript(trusted)
    try:
        result = extract_with_own_llm(
            trusted,
            instructions="stub instructions for the deterministic regression set",
            complete=_complete,
        )
    except OwnExtractionError as exc:
        return CaseResult(
            case_id=str(case.get("id", "")),
            candidates=0,
            dropped=exc.dropped,
            payload_parsed=exc.payload_parsed,
            candidate_texts=(),
            transcript=transcript,
            error=exc.reason,
        )
    return CaseResult(
        case_id=str(case.get("id", "")),
        candidates=len(result.candidates),
        dropped=result.dropped,
        payload_parsed=result.payload_parsed,
        candidate_texts=result.candidates,
        transcript=transcript,
    )


@dataclass(frozen=True)
class RegressionMetrics:
    """回归集的汇总指标（地板比对这些）。"""

    total_cases: int
    #: 候选数与期望一致的用例占比。
    candidate_match_rate: float
    #: payload 成功解析的用例占比。
    payload_parse_rate: float
    #: 空抽率：抽不出任何事实的用例占比（寒暄是合法的，所以不是 0）。
    empty_rate: float
    #: 中文保留率：期望保留的中文片段实际在候选里的占比。
    chinese_retention_rate: float
    #: 受信角色过滤：不该出现在 transcript 里的片段确实没出现。
    role_filter_rate: float
    #: 被观测到的丢弃数（模型给了但没吃下）。
    dropped_total: int
    #: 失败的用例 id（断言不成立的）。
    failed_cases: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_cases": self.total_cases,
            "candidate_match_rate": round(self.candidate_match_rate, 6),
            "payload_parse_rate": round(self.payload_parse_rate, 6),
            "empty_rate": round(self.empty_rate, 6),
            "chinese_retention_rate": round(self.chinese_retention_rate, 6),
            "role_filter_rate": round(self.role_filter_rate, 6),
            "dropped_total": self.dropped_total,
            "failed_cases": list(self.failed_cases),
        }


def evaluate_case(case: dict[str, Any], result: CaseResult) -> list[str]:
    """返回该用例的失败原因列表（空 = 通过）。"""

    failures: list[str] = []
    case_id = str(case.get("id", ""))

    expected_candidates = case.get("expect_candidates")
    if isinstance(expected_candidates, int) and result.candidates != expected_candidates:
        failures.append(
            f"{case_id}: candidates {result.candidates} != expected {expected_candidates}"
        )

    expected_dropped = case.get("expect_dropped")
    if isinstance(expected_dropped, int) and result.dropped != expected_dropped:
        failures.append(f"{case_id}: dropped {result.dropped} != expected {expected_dropped}")

    expected_parsed = case.get("expect_payload_parsed")
    if isinstance(expected_parsed, bool) and result.payload_parsed != expected_parsed:
        failures.append(
            f"{case_id}: payload_parsed {result.payload_parsed} != expected {expected_parsed}"
        )

    for fragment in case.get("expect_chinese_kept", []) or []:
        if not any(str(fragment) in text for text in result.candidate_texts):
            failures.append(f"{case_id}: chinese fragment lost: {fragment!r}")

    for fragment in case.get("expect_transcript_excludes", []) or []:
        if str(fragment) in result.transcript:
            failures.append(f"{case_id}: transcript leaked: {fragment!r}")

    if result.error:
        failures.append(f"{case_id}: unexpected extraction error: {result.error}")

    return failures


def run_regression() -> tuple[RegressionMetrics, list[str]]:
    """跑整个回归集，返回（指标, 失败原因列表）。"""

    cases = load_cases()
    failures: list[str] = []
    candidate_ok = 0
    parse_ok = 0
    empty = 0
    chinese_expected = 0
    chinese_kept = 0
    role_expected = 0
    role_ok = 0
    dropped_total = 0

    for case in cases:
        result = run_case(case)
        failures.extend(evaluate_case(case, result))
        dropped_total += result.dropped

        expected_candidates = case.get("expect_candidates")
        if isinstance(expected_candidates, int) and result.candidates == expected_candidates:
            candidate_ok += 1
        if result.payload_parsed:
            parse_ok += 1
        if result.candidates == 0:
            empty += 1

        for fragment in case.get("expect_chinese_kept", []) or []:
            chinese_expected += 1
            if any(str(fragment) in text for text in result.candidate_texts):
                chinese_kept += 1

        for fragment in case.get("expect_transcript_excludes", []) or []:
            role_expected += 1
            if str(fragment) not in result.transcript:
                role_ok += 1

    total = len(cases)
    metrics = RegressionMetrics(
        total_cases=total,
        candidate_match_rate=candidate_ok / total if total else 0.0,
        payload_parse_rate=parse_ok / total if total else 0.0,
        empty_rate=empty / total if total else 0.0,
        chinese_retention_rate=chinese_kept / chinese_expected if chinese_expected else 1.0,
        role_filter_rate=role_ok / role_expected if role_expected else 1.0,
        dropped_total=dropped_total,
        failed_cases=tuple(failure.split(":", 1)[0] for failure in failures if ":" in failure),
    )
    return metrics, failures


__all__ = [
    "CASES_PATH",
    "CaseResult",
    "RegressionMetrics",
    "evaluate_case",
    "load_cases",
    "run_case",
    "run_regression",
]
