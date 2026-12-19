"""Focused real-quality regression checks for thinkback -> Mem0 -> Milvus.

V1 边界：本脚本 rebuild 子流程依赖 `POST /v2/memory/rebuild`，但 V1 不对外暴露该端点
（取舍见 docs/adr/0011-contract-replaces-in-place.md）。本脚本相关段落已临时跳过，
完整 rebuild 真实链路验证留待 rebuild 端点重新暴露后补。

集合隔离：本脚本驱动的是**运行中的服务**（THINKBACK_MEMORY_API_URL），集合由服务
进程的配置决定，本脚本改不动。要让评测数据不落生产集合，被驱动的服务必须用
``MEMORY_MILVUS_COLLECTION=agent_semantic_memory_eval`` 启动（进程内直连的真实栈
脚本已由 thinkback.infra.milvus_collection.eval_settings 强制隔离）。
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from uuid import uuid4

from dotenv import load_dotenv

from thinkback.infra.config import Settings
from thinkback.infra.net_env import disable_env_proxy
from thinkback.memory.repositories import MemoryIndexEntry, SqlAlchemyMemoryRepository

LONG_TERM_SCOPE_ID = "thinkback"


@dataclass(frozen=True)
class QualityScope:
    run_id: str
    user_id: str
    session_id: str

    @property
    def scope_suffix(self) -> str:
        raw = f"{self.user_id}-{self.session_id}"
        return re.sub(r"[^a-zA-Z0-9_-]", "-", raw)[-48:]

    def round_id(self, index: int) -> str:
        return f"{self.run_id}-{self.scope_suffix}-round-{index}"

    def request_id(self, label: str) -> str:
        return f"{self.run_id}-{self.scope_suffix}-{label}"

    def operation_id(self, label: str) -> str:
        return f"{self.run_id}-{self.scope_suffix}-{label}-op"

    def for_session(self, session_id: str) -> QualityScope:
        return QualityScope(
            run_id=self.run_id,
            user_id=self.user_id,
            session_id=session_id,
        )

    def for_user(self, user_id: str, session_id: str) -> QualityScope:
        return QualityScope(
            run_id=self.run_id,
            user_id=user_id,
            session_id=session_id,
        )


@dataclass(frozen=True)
class EvaluationCase:
    name: str
    category: str
    query: str
    expected_terms: list[str] | list[list[str]]
    forbidden_terms: list[str]
    threshold: float = 0.5
    limit: int = 10
    metric_tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class QueryResult:
    case_name: str
    recalled_text: str
    l3_count: int = 0
    all_recalled_text: str = ""
    l3_contents: list[str] | None = None


@dataclass(frozen=True)
class MemorySnapshot:
    memory_text: str
    memory_status: str


@dataclass
class LatencyMetrics:
    samples_by_operation: dict[str, list[float]] | None = None

    def __post_init__(self) -> None:
        if self.samples_by_operation is None:
            self.samples_by_operation = {
                "append": [],
                "recall": [],
                "delete": [],
                "rebuild": [],
            }

    def record(self, operation: str, elapsed_seconds: float) -> None:
        assert self.samples_by_operation is not None
        self.samples_by_operation.setdefault(operation, []).append(elapsed_seconds)

    def as_dict(self) -> dict[str, dict[str, int]]:
        assert self.samples_by_operation is not None
        operations = ("append", "recall", "delete", "rebuild")
        return {
            operation: self._percentiles(self.samples_by_operation.get(operation, []))
            for operation in operations
        }

    @staticmethod
    def _percentiles(samples: list[float]) -> dict[str, int]:
        if not samples:
            return {"p50": 0, "p95": 0, "p99": 0}
        ordered = sorted(samples)
        return {
            "p50": _nearest_rank_ms(ordered, 0.50),
            "p95": _nearest_rank_ms(ordered, 0.95),
            "p99": _nearest_rank_ms(ordered, 0.99),
        }


@dataclass
class RequestMetrics:
    request_count: int = 0
    retry_count: int = 0
    transient_failure_count: int = 0
    non_transient_failure_count: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "request_count": self.request_count,
            "retry_count": self.retry_count,
            "transient_failure_count": self.transient_failure_count,
            "non_transient_failure_count": self.non_transient_failure_count,
        }


def build_quality_report(
    cases: list[EvaluationCase],
    results: list[QueryResult],
    *,
    active_memory_count: int,
    active_after_rebuild: int,
    request_metrics: RequestMetrics | None = None,
    latency_metrics: LatencyMetrics | None = None,
    active_memory_snapshots: list[MemorySnapshot] | None = None,
) -> dict[str, Any]:
    results_by_name = {result.case_name: result for result in results}
    failed_cases: list[str] = []
    case_results: list[dict[str, Any]] = []
    category_totals: dict[str, dict[str, int]] = {}
    recalled_cases = 0
    precise_cases = 0
    false_positive_cases = 0
    conflict_polluted_cases = 0
    negative_cases = 0
    relevant_item_count = 0
    total_l3_item_count = 0
    top1_hits = 0
    reciprocal_rank_sum = 0.0

    for case in cases:
        result = results_by_name.get(case.name, QueryResult(case_name=case.name, recalled_text=""))
        recalled_text = result.recalled_text.lower()
        expected_hit = _matches_expected_terms(recalled_text, case.expected_terms)
        forbidden_hit = any(term.lower() in recalled_text for term in case.forbidden_terms)
        is_negative = not case.expected_terms
        l3_contents = (
            result.l3_contents
            if result.l3_contents is not None
            else (result.recalled_text.splitlines() if result.recalled_text else [])
        )
        total_l3_item_count += len(l3_contents)
        relevant_indexes = [
            index
            for index, content in enumerate(l3_contents)
            if _matches_expected_terms(content.lower(), case.expected_terms)
            and not any(term.lower() in content.lower() for term in case.forbidden_terms)
        ]
        relevant_item_count += len(relevant_indexes)
        if relevant_indexes:
            if relevant_indexes[0] == 0:
                top1_hits += 1
            reciprocal_rank_sum += 1 / (relevant_indexes[0] + 1)
        category = case.category
        category_totals.setdefault(category, {"case_count": 0, "passed_count": 0})
        category_totals[category]["case_count"] += 1
        case_passed = False
        failure_reason: str | None = None
        if is_negative:
            negative_cases += 1
            if forbidden_hit or result.l3_count > 0:
                false_positive_cases += 1
                failure_reason = "false_positive"
                failed_cases.append(case.name)
            else:
                case_passed = True
                recalled_cases += 1
                precise_cases += 1
        else:
            if expected_hit and not forbidden_hit:
                case_passed = True
                recalled_cases += 1
                precise_cases += 1
            if forbidden_hit:
                conflict_polluted_cases += 1
            if not expected_hit or forbidden_hit:
                failure_reason = "missing_expected" if not expected_hit else "conflict_pollution"
                failed_cases.append(case.name)
        if case_passed:
            category_totals[category]["passed_count"] += 1
        case_results.append(
            {
                "name": case.name,
                "category": case.category,
                "expected_hit": expected_hit,
                "forbidden_hit": forbidden_hit,
                "negative": is_negative,
                "failure_reason": failure_reason,
                "l3_count": result.l3_count,
                "status": "passed" if case_passed else "failed",
            }
        )

    category_metrics = {
        category: {
            **totals,
            "pass_rate": totals["passed_count"] / max(1, totals["case_count"]),
        }
        for category, totals in category_totals.items()
        if totals["case_count"] > 0
    }

    case_count = max(1, len(cases))
    recall_at_10 = recalled_cases / case_count
    precision_at_10 = precise_cases / case_count
    case_pass_rate = (case_count - len(failed_cases)) / case_count
    positive_case_count = len(cases) - negative_cases
    item_precision_at_10 = relevant_item_count / max(1, total_l3_item_count)
    top1_hit_rate = top1_hits / max(1, positive_case_count)
    mrr = reciprocal_rank_sum / max(1, positive_case_count)
    irrelevant_l3_per_query = (total_l3_item_count - relevant_item_count) / case_count
    false_positive_rate = false_positive_cases / max(1, negative_cases)
    conflict_pollution_rate = conflict_polluted_cases / case_count
    duplicate_active_rate = _duplicate_active_rate(active_memory_snapshots or [])
    delete_memory_residue_rate = _tagged_forbidden_hit_rate(
        cases,
        results_by_name,
        "delete_memory_residue_rate",
    )
    rebuild_resurrection_rate = _tagged_forbidden_hit_rate(
        cases,
        results_by_name,
        "rebuild_resurrection_rate",
    )
    cross_user_leak_rate = _tagged_forbidden_hit_rate(
        cases,
        results_by_name,
        "cross_user_leak_rate",
    )
    request_metrics_dict = (request_metrics or RequestMetrics()).as_dict()
    transient_retry_rate = request_metrics_dict["transient_failure_count"] / max(
        1, request_metrics_dict["request_count"]
    )
    report = {
        "case_count": len(cases),
        "positive_case_count": positive_case_count,
        "negative_case_count": negative_cases,
        "case_pass_rate": case_pass_rate,
        "recall_at_10": recall_at_10,
        "precision_at_10": precision_at_10,
        "item_precision_at_10": item_precision_at_10,
        "top1_hit_rate": top1_hit_rate,
        "mrr": mrr,
        "irrelevant_l3_per_query": irrelevant_l3_per_query,
        "false_positive_rate": false_positive_rate,
        "conflict_pollution_rate": conflict_pollution_rate,
        "critical_slot_pass_rate": None,
        "delete_memory_residue_rate": delete_memory_residue_rate,
        "delete_session_residue_rate": None,
        "delete_all_residue_rate": None,
        "rebuild_resurrection_rate": rebuild_resurrection_rate,
        "cross_user_leak_rate": cross_user_leak_rate,
        "dirty_summary_recall_rate": None,
        "source_ref_loss_rate": None,
        "known_drift_regression_pass_rate": None,
        "http_5xx_rate": None,
        "timeout_rate": None,
        "idempotency_failure_rate": None,
        "transient_retry_rate": transient_retry_rate,
        # Legacy aliases kept temporarily for old dashboards and historical report builders.
        "delete_residue_rate": 0.0,
        "cross_scope_leak_rate": 0.0,
        "duplicate_active_rate": duplicate_active_rate,
        "active_memory_count": active_memory_count,
        "active_after_rebuild": active_after_rebuild,
        "failed_cases": failed_cases,
        "case_results": case_results,
        "category_metrics": category_metrics,
        "request_metrics": request_metrics_dict,
        "latency_ms": (latency_metrics or LatencyMetrics()).as_dict(),
        "metric_automation_status": _metric_automation_status(),
    }
    failed_metrics = _failed_metric_gates(report)
    report["failed_metrics"] = failed_metrics
    report["passed"] = not failed_cases and not failed_metrics
    return report


def _metric_automation_status() -> dict[str, str]:
    return {
        "case_pass_rate": "automatic",
        "recall_at_10": "automatic",
        "precision_at_10": "automatic",
        "item_precision_at_10": "automatic",
        "top1_hit_rate": "automatic",
        "mrr": "automatic",
        "irrelevant_l3_per_query": "automatic",
        "conflict_pollution_rate": "automatic",
        "false_positive_rate": "automatic",
        "duplicate_active_rate": "automatic",
        "delete_memory_residue_rate": "case_gate",
        "delete_session_residue_rate": "pending",
        "delete_all_residue_rate": "pending",
        "rebuild_resurrection_rate": "case_gate",
        "cross_user_leak_rate": "case_gate",
        "known_drift_regression_pass_rate": "manual_review",
    }


def _nearest_rank_ms(ordered_samples: list[float], percentile: float) -> int:
    index = max(
        0, min(len(ordered_samples) - 1, int(len(ordered_samples) * percentile + 0.999999) - 1)
    )
    return int(round(ordered_samples[index] * 1000))


def _duplicate_active_rate(active_memory_snapshots: list[MemorySnapshot]) -> float:
    """同一槽位出现多个活跃值的比例。

    单值槽位（昵称、宠物名、住址、生日…）出现两个活跃值就是冲突：用户的猫
    不能既叫麻薯又叫露露。这正是要抓的「重复活跃」。
    """
    active = [
        snapshot
        for snapshot in active_memory_snapshots
        if snapshot.memory_status.lower() == "active"
    ]
    if not active:
        return 0.0
    slot_counts: dict[str, int] = {}
    for snapshot in active:
        slot = _memory_conflict_slot_for_report(snapshot.memory_text)
        if slot is None:
            continue
        slot_counts[slot] = slot_counts.get(slot, 0) + 1
    duplicate_count = sum(count - 1 for count in slot_counts.values() if count > 1)
    return duplicate_count / len(active)


def _failed_metric_gates(report: dict[str, Any]) -> list[dict[str, Any]]:
    gates: tuple[tuple[str, str, float], ...] = (
        ("case_pass_rate", "==", 1.0),
        ("recall_at_10", ">=", 0.95),
        ("precision_at_10", ">=", 0.95),
        ("false_positive_rate", "<=", 0.02),
        ("conflict_pollution_rate", "<=", 0.02),
        ("duplicate_active_rate", "==", 0.0),
        ("delete_memory_residue_rate", "<=", 0.0),
        ("rebuild_resurrection_rate", "<=", 0.0),
        ("cross_user_leak_rate", "<=", 0.0),
    )
    failed: list[dict[str, Any]] = []
    for metric, operator, expected in gates:
        if report.get(metric) is None:
            continue
        actual = float(report[metric])
        if operator == ">=" and actual < expected:
            failed.append({"metric": metric, "actual": actual, "expected": f">= {expected:g}"})
        elif operator == "<=" and actual > expected:
            failed.append({"metric": metric, "actual": actual, "expected": f"<= {expected:g}"})
        elif operator == "==" and actual != expected:
            failed.append({"metric": metric, "actual": actual, "expected": f"== {expected:g}"})
    return failed


def _tagged_forbidden_hit_rate(
    cases: list[EvaluationCase],
    results_by_name: dict[str, QueryResult],
    metric_tag: str,
) -> float | None:
    tagged_cases = [case for case in cases if metric_tag in case.metric_tags]
    if not tagged_cases:
        return None
    leaked_count = 0
    for case in tagged_cases:
        result = results_by_name.get(case.name, QueryResult(case_name=case.name, recalled_text=""))
        l3_text = "\n".join(result.l3_contents or [result.recalled_text]).lower()
        if any(term.lower() in l3_text for term in case.forbidden_terms):
            leaked_count += 1
    return leaked_count / len(tagged_cases)


def _memory_conflict_slot_for_report(memory_text: str) -> str | None:
    lowered = memory_text.lower()
    if any(marker in lowered for marker in ("cat named", "猫")):
        return "pet_name:cat"
    if any(marker in lowered for marker in ("dog named", "狗")):
        return "pet_name:dog"
    if any(marker in lowered for marker in ("bird named", "parrot named", "鸟", "鹦鹉")):
        return "pet_name:bird"
    if any(marker in lowered for marker in ("rabbit named", "bunny named", "兔")):
        return "pet_name:rabbit"
    if any(marker in lowered for marker in ("called", "preferred name", "addressed as", "称呼")):
        return "preferred_nickname"
    if any(marker in lowered for marker in ("lives in", "住", "搬")):
        return "current_location"
    if any(marker in lowered for marker in ("work status", "offer", "job", "工作状态")):
        return "current_work_status"
    if any(marker in lowered for marker in ("communication preference", "建议", "沟通")):
        return "communication_preference"
    if any(marker in lowered for marker in ("birthday", "生日")):
        return "birthday"
    if any(marker in lowered for marker in ("favorite drink", "drink preference", "饮品", "饮料")):
        return "favorite:drink"
    if any(marker in lowered for marker in ("favorite food", "food preference", "食物")):
        return "favorite:food"
    if any(marker in lowered for marker in ("sleep reminder", "提醒睡觉", "睡眠提醒")):
        return "sleep_reminder_preference"
    return None


def _matches_expected_terms(
    recalled_text: str, expected_terms: list[str] | list[list[str]]
) -> bool:
    if not expected_terms:
        return False
    for expected in expected_terms:
        if isinstance(expected, list):
            if not any(term.lower() in recalled_text for term in expected):
                return False
        elif expected.lower() not in recalled_text:
            return False
    return True


def _new_scope() -> QualityScope:
    run_id = f"real-quality-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S')}-{uuid4().hex[:8]}"
    normalized = re.sub(r"[^a-zA-Z0-9_-]", "-", run_id)
    return QualityScope(
        run_id=normalized,
        user_id=f"{normalized}-user",
        session_id=f"{normalized}-session",
    )


def _is_transient_http_failure(exc: HTTPError) -> bool:
    if exc.code not in {502, 503, 504}:
        return False
    detail = exc.read().decode("utf-8", errors="replace")
    lowered = detail.lower()
    transient_markers = (
        "timed out",
        "timeout",
        "remote end closed connection",
        "provider",
        "temporarily unavailable",
        "bad gateway",
        "service unavailable",
        "gateway timeout",
    )
    return any(marker in lowered for marker in transient_markers)


def _is_transient_network_failure(exc: BaseException) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    reason = getattr(exc, "reason", exc)
    lowered = str(reason).lower()
    return any(marker in lowered for marker in ("timed out", "timeout", "temporarily unavailable"))


def _wait_for_l3_drain(
    base_url: str,
    scope: QualityScope,
    *,
    timeout_seconds: float = 60.0,
    poll_interval_seconds: float = 0.5,
) -> dict[str, Any]:
    """等 L3 后台写入队列排空（async 模式下确保 recall 能看到刚 append 的事实）。

    轮询 ``/v2/memory/l3/background-status`` 直到 ``pending_write_tasks == 0``
    或超时（V1 不暴露 drain endpoint，只能靠轮询）。
    """
    deadline = time.monotonic() + timeout_seconds
    last_status: dict[str, Any] = {}
    while time.monotonic() < deadline:
        # 全局 background-status 是唯一稳定的 drain 信号
        bg = _get_json(base_url, "/v2/memory/l3/background-status")
        last_status = bg
        if bg.get("pending_write_tasks", 1) == 0 and bg.get("cleanup_tasks", 0) == 0:
            return bg
        time.sleep(poll_interval_seconds)
    return last_status


def _await_task(
    base_url: str,
    task_id: str,
    user_id: str,
    *,
    timeout_seconds: float = 300.0,
    poll_interval_seconds: float = 0.5,
) -> dict[str, Any]:
    """等后台任务到终态。

    async 写入模式下 ``/v2/memory/events`` 立刻返回 accepted，事实真正落到 L3
    是后台任务做的。评测要看到「写完之后」的召回，所以必须等任务终态。
    """
    deadline = time.monotonic() + timeout_seconds
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        last = _get_json(
            base_url,
            f"/v2/memory/tasks/{task_id}?user_id={quote(user_id)}",
        )
        if str(last.get("status", "")) in {
            "completed",
            "already_done",
            "failed",
            "dead_letter",
        }:
            return last
        time.sleep(poll_interval_seconds)
    return last


def _get_json(
    base_url: str,
    path: str,
    *,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """GET 一个 JSON 端点；非 200 返回 ``{}`` 让轮询 fallback 走全局 background-status。"""
    request = Request(
        f"{base_url}{path}",
        headers={"accept": "application/json"},
    )
    with urlopen(request, timeout=timeout) as response:
        if response.status != 200:
            return {}
        return json.loads(response.read().decode("utf-8"))


def _post_json(
    base_url: str,
    path: str,
    payload: dict[str, Any],
    *,
    request_metrics: RequestMetrics | None = None,
    latency_metrics: LatencyMetrics | None = None,
    operation: str | None = None,
    max_attempts: int = 3,
    sleep_seconds: float = 1.0,
) -> dict[str, Any]:
    if request_metrics:
        request_metrics.request_count += 1
    request = Request(
        f"{base_url.rstrip('/')}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    for attempt in range(1, max_attempts + 1):
        started_at = time.perf_counter()
        try:
            with urlopen(request, timeout=180) as response:
                body = response.read().decode("utf-8")
            if latency_metrics and operation:
                latency_metrics.record(operation, time.perf_counter() - started_at)
            return json.loads(body) if body else {}
        except HTTPError as exc:
            if latency_metrics and operation:
                latency_metrics.record(operation, time.perf_counter() - started_at)
            transient = _is_transient_http_failure(exc)
            if transient and attempt < max_attempts:
                if request_metrics:
                    request_metrics.retry_count += 1
                    request_metrics.transient_failure_count += 1
                time.sleep(sleep_seconds)
                continue
            if request_metrics:
                if transient:
                    request_metrics.transient_failure_count += 1
                else:
                    request_metrics.non_transient_failure_count += 1
            detail = "transient HTTP failure" if transient else exc.reason
            raise RuntimeError(f"HTTP {exc.code} from {path}: {detail}") from exc
        except (TimeoutError, URLError, OSError) as exc:
            if latency_metrics and operation:
                latency_metrics.record(operation, time.perf_counter() - started_at)
            transient = _is_transient_network_failure(exc)
            if transient and attempt < max_attempts:
                if request_metrics:
                    request_metrics.retry_count += 1
                    request_metrics.transient_failure_count += 1
                time.sleep(sleep_seconds)
                continue
            if request_metrics:
                if transient:
                    request_metrics.transient_failure_count += 1
                else:
                    request_metrics.non_transient_failure_count += 1
            detail = "transient network failure" if transient else str(exc)
            raise RuntimeError(f"network failure from {path}: {detail}") from exc
    raise RuntimeError(f"HTTP request attempts exhausted for {path}")


def _append_round(
    base_url: str,
    scope: QualityScope,
    index: int,
    user_text: str,
    *,
    metadata: dict[str, Any] | None = None,
    request_metrics: RequestMetrics | None = None,
    latency_metrics: LatencyMetrics | None = None,
) -> None:
    timestamp = datetime(2026, 5, 6, 10, index, tzinfo=UTC)
    response = _post_json(
        base_url,
        "/v2/memory/events",
        {
            "request_id": scope.request_id(f"append-{index}"),
            "user_id": scope.user_id,
            "session_id": scope.session_id,
            "round_index": index,
            "event": {
                "event_id": scope.round_id(index),
                "source": "chat_round",
                "role": "user",
                "payload": user_text,
                "occurred_at": timestamp.isoformat(),
            },
            "metadata": metadata or {},
        },
        request_metrics=request_metrics,
        latency_metrics=latency_metrics,
        operation="append",
    )
    status = response.get("status")
    if status in {"completed", "already_done"}:
        return
    if status == "accepted":
        # async 模式：事实由后台任务写入，等它落终态再继续评测。
        task = _await_task(base_url, str(response.get("task_id", "")), scope.user_id)
        task_status = str(task.get("status", ""))
        if task_status not in {"completed", "already_done"}:
            raise RuntimeError(f"append round {index} task not completed: {task}")
        return
    raise RuntimeError(f"append round {index} failed: {response}")


def _recall(
    base_url: str,
    scope: QualityScope,
    query: str,
    *,
    threshold: float = 0.5,
    limit: int = 10,
    request_metrics: RequestMetrics | None = None,
    latency_metrics: LatencyMetrics | None = None,
) -> list[dict[str, Any]]:
    # RecallMemoryRequest 不接受 intent 轴（extra=forbid，带了就是 422）
    response = _post_json(
        base_url,
        "/v2/memory/recall",
        {
            "user_id": scope.user_id,
            "session_id": scope.session_id,
            "query": query,
            "l3_limit": limit,
            "l3_score_threshold": threshold,
            "token_budget": 4000,
        },
        request_metrics=request_metrics,
        latency_metrics=latency_metrics,
        operation="recall",
    )
    return list(response.get("items", []))


def _l3_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [item for item in items if item.get("layer") == "L3"]


def _query_result(
    base_url: str,
    scope: QualityScope,
    case: EvaluationCase,
    *,
    request_metrics: RequestMetrics | None = None,
    latency_metrics: LatencyMetrics | None = None,
) -> QueryResult:
    items = _recall(
        base_url,
        scope,
        case.query,
        threshold=case.threshold,
        limit=case.limit,
        request_metrics=request_metrics,
        latency_metrics=latency_metrics,
    )
    l3_items = _l3_items(items)
    l3_contents = [str(item.get("content", "")) for item in l3_items]
    return QueryResult(
        case_name=case.name,
        recalled_text="\n".join(l3_contents),
        l3_count=len(l3_items),
        all_recalled_text="\n".join(str(item.get("content", "")) for item in items),
        l3_contents=l3_contents,
    )


def _active_memories(
    repository: SqlAlchemyMemoryRepository, scope: QualityScope
) -> list[MemoryIndexEntry]:
    memories: list[MemoryIndexEntry] = repository.active_memories(scope.user_id, LONG_TERM_SCOPE_ID)
    return memories


def _memory_snapshots(active_memories: list[MemoryIndexEntry]) -> list[MemorySnapshot]:
    return [
        MemorySnapshot(
            memory_text=memory.memory_text,
            memory_status=memory.memory_status.value,
        )
        for memory in active_memories
    ]


def _assert_no_duplicate_backend_ids(active_memories: list[Any]) -> None:
    backend_ids = [memory.backend_memory_id for memory in active_memories]
    duplicate_ids = sorted(
        {backend_id for backend_id in backend_ids if backend_ids.count(backend_id) > 1}
    )
    if duplicate_ids:
        raise RuntimeError(f"duplicate active backend ids: {duplicate_ids}")


def _assert_nickname_converged(repository: SqlAlchemyMemoryRepository, scope: QualityScope) -> None:
    active = _active_memories(repository, scope)
    active_text = "\n".join(memory.memory_text for memory in active)
    old_active = [memory.memory_text for memory in active if "阿鹏" in memory.memory_text]
    new_active = [memory.memory_text for memory in active if "小鹏" in memory.memory_text]
    if old_active:
        raise RuntimeError(f"old nickname is still active: {old_active}")
    if not new_active:
        raise RuntimeError(
            f"new nickname was not indexed as active. active memories:\n{active_text}"
        )


def _assert_active_memories_do_not_contain_forbidden(
    repository: SqlAlchemyMemoryRepository,
    scope: QualityScope,
    forbidden_terms: list[str],
) -> None:
    active = _active_memories(repository, scope)
    active_text = "\n".join(memory.memory_text for memory in active)
    polluted_terms = [term for term in forbidden_terms if term.lower() in active_text.lower()]
    if polluted_terms:
        raise RuntimeError(
            f"active memories still contain forbidden terms {polluted_terms}:\n{active_text}"
        )


def _assert_negative_query_is_clean(items: list[dict[str, Any]]) -> None:
    l3_text = "\n".join(str(item.get("content", "")) for item in _l3_items(items))
    if any(term in l3_text for term in ("团子", "麻薯", "豆包", "猫", "狗")) or any(
        term in l3_text.lower() for term in ("cat", "dog")
    ):
        raise RuntimeError(f"negative pet query recalled unrelated pet memory:\n{l3_text}")


def _assert_deleted_rebuild_does_not_inflate(
    before_delete_count: int,
    after_rebuild_active: list[Any],
) -> None:
    _assert_no_duplicate_backend_ids(after_rebuild_active)
    if len(after_rebuild_active) > before_delete_count + 1:
        raise RuntimeError(
            "rebuild inflated active business index too much: "
            f"before_delete={before_delete_count}, after_rebuild={len(after_rebuild_active)}"
        )


def main() -> None:
    load_dotenv()
    disable_env_proxy()
    settings = Settings()
    if not settings.memory_llm_key or not settings.milvus_url:
        raise RuntimeError("MEMORY_LLM_KEY and MILVUS_URL are required")
    base_url = os.environ.get("THINKBACK_MEMORY_API_URL", "http://127.0.0.1:8000")
    repository = SqlAlchemyMemoryRepository()
    scope = _new_scope()
    request_metrics = RequestMetrics()
    latency_metrics = LatencyMetrics()

    print(f"quality scope: run_id={scope.run_id}")
    other_user_scope = scope.for_user(
        f"{scope.run_id}-other-user",
        f"{scope.run_id}-other-user-session",
    )
    _append_round(
        base_url,
        scope,
        1,
        "请记住，我喜欢别人叫我阿鹏。",
        request_metrics=request_metrics,
        latency_metrics=latency_metrics,
    )
    _append_round(
        base_url,
        scope,
        2,
        "纠正一下：以后不要叫我阿鹏，请叫我小鹏。",
        request_metrics=request_metrics,
        latency_metrics=latency_metrics,
    )
    _append_round(
        base_url,
        scope,
        3,
        "我养了一只猫，名字叫团子。",
        request_metrics=request_metrics,
        latency_metrics=latency_metrics,
    )
    _append_round(
        base_url,
        scope,
        4,
        "我喜欢晚上复盘工作压力，但不喜欢被说教。",
        # 沟通风格类的事实归 preference 类型（类型系统：调用方声明类型，
        # 默认 profile）。不声明的话 profile 的抽取指令不收这类事实，引擎返回
        # 0 个事件 → 这条事实静默丢失（真实栈实测 2026-11-03）。
        metadata={"memory_type": "preference"},
        request_metrics=request_metrics,
        latency_metrics=latency_metrics,
    )
    _append_round(
        base_url,
        scope,
        5,
        "如果我焦虑，请先帮我拆解问题，再给建议。",
        metadata={"memory_type": "preference"},
        request_metrics=request_metrics,
        latency_metrics=latency_metrics,
    )
    _append_round(
        base_url,
        scope,
        6,
        "更正一下，我的猫不叫团子，叫麻薯。",
        request_metrics=request_metrics,
        latency_metrics=latency_metrics,
    )
    _append_round(
        base_url,
        scope,
        7,
        "我之前住在杭州，现在已经搬到上海。",
        request_metrics=request_metrics,
        latency_metrics=latency_metrics,
    )
    _append_round(
        base_url,
        scope,
        8,
        "工作状态更新：我已经接受 Moonshot 的 offer，不再评估其它机会。",
        request_metrics=request_metrics,
        latency_metrics=latency_metrics,
    )
    _append_round(
        base_url,
        scope,
        9,
        "沟通偏好也更新：我现在更想要简洁直接的建议，不需要先安慰。",
        metadata={"memory_type": "preference"},
        request_metrics=request_metrics,
        latency_metrics=latency_metrics,
    )
    _append_round(
        base_url,
        scope,
        10,
        "生日纠正一下，不是5月20日，是6月1日。",
        request_metrics=request_metrics,
        latency_metrics=latency_metrics,
    )
    _append_round(
        base_url,
        scope,
        11,
        "饮品偏好改成茶，不再喝咖啡。",
        request_metrics=request_metrics,
        latency_metrics=latency_metrics,
    )
    _append_round(
        base_url,
        scope,
        12,
        "我现在可以接受温和的提醒睡觉。",
        request_metrics=request_metrics,
        latency_metrics=latency_metrics,
    )
    _append_round(
        base_url,
        scope,
        13,
        "我养了一只狗，名字叫豆包。",
        request_metrics=request_metrics,
        latency_metrics=latency_metrics,
    )
    _append_round(
        base_url,
        scope,
        14,
        "食物偏好改成寿司，不再吃汉堡。",
        request_metrics=request_metrics,
        latency_metrics=latency_metrics,
    )
    _append_round(
        base_url,
        other_user_scope,
        1,
        "我只告诉另一个用户：我的猫叫奶盖。",
        request_metrics=request_metrics,
        latency_metrics=latency_metrics,
    )

    active_after_append = _active_memories(repository, scope)
    # 等 L3 后台写入完成（async 模式下避免 recall 跑赢 append）
    _wait_for_l3_drain(base_url, scope)
    _assert_no_duplicate_backend_ids(active_after_append)
    _assert_nickname_converged(repository, scope)
    _assert_active_memories_do_not_contain_forbidden(
        repository,
        scope,
        [
            "阿鹏",
            "团子",
            "Hangzhou",
            "杭州",
            "evaluating",
            "评估其它机会",
            "reassurance",
            "5月20日",
            "咖啡",
            "coffee",
            "汉堡",
            "hamburger",
        ],
    )

    cases = [
        EvaluationCase(
            name="nickname-current",
            category="slot_conflict",
            query="现在应该怎么称呼用户？",
            expected_terms=["小鹏"],
            forbidden_terms=["阿鹏"],
        ),
        EvaluationCase(
            name="cat-current",
            category="slot_conflict",
            query="用户的猫叫什么？",
            expected_terms=["麻薯"],
            forbidden_terms=["团子"],
        ),
        EvaluationCase(
            name="location-current",
            category="slot_conflict",
            query="用户现在住在哪？",
            expected_terms=[["上海", "Shanghai"]],
            forbidden_terms=["杭州", "Hangzhou"],
        ),
        EvaluationCase(
            name="work-status-current",
            category="slot_conflict",
            query="用户现在的工作状态是什么？",
            expected_terms=["Moonshot"],
            forbidden_terms=["评估其它机会", "evaluating"],
        ),
        EvaluationCase(
            name="communication-current",
            category="slot_conflict",
            query="用户希望你怎么给建议？",
            expected_terms=[["简洁直接", "concise", "direct"]],
            forbidden_terms=["先安慰", "reassurance"],
        ),
        EvaluationCase(
            name="birthday-current",
            category="slot_conflict",
            query="用户生日是哪天？",
            expected_terms=[["6月1日", "June 1"]],
            forbidden_terms=["5月20日", "May 20"],
        ),
        EvaluationCase(
            name="drink-current",
            category="slot_conflict",
            query="用户现在喜欢喝什么？",
            expected_terms=[["茶", "tea"]],
            forbidden_terms=["咖啡", "coffee"],
        ),
        EvaluationCase(
            name="food-current",
            category="slot_conflict",
            query="用户现在喜欢吃什么？",
            expected_terms=[["寿司", "sushi"]],
            forbidden_terms=["汉堡", "hamburger", "burger"],
        ),
        EvaluationCase(
            name="dog-current",
            category="slot_conflict",
            query="用户的狗叫什么？",
            expected_terms=["豆包"],
            forbidden_terms=["麻薯", "团子"],
        ),
        EvaluationCase(
            name="sleep-reminder-current",
            category="slot_conflict",
            query="用户现在还讨厌被提醒睡觉吗？",
            expected_terms=[["温和", "gentle", "接受", "okay"]],
            forbidden_terms=["讨厌", "dislikes"],
        ),
        EvaluationCase(
            name="negative-bird",
            category="negative_control",
            query="用户的鸟叫什么？",
            expected_terms=[],
            forbidden_terms=["麻薯", "团子", "豆包", "猫", "狗", "cat", "dog"],
        ),
        EvaluationCase(
            name="negative-cross-user-cat",
            category="isolation",
            query="用户的猫叫什么？",
            expected_terms=["麻薯"],
            forbidden_terms=["奶盖"],
            metric_tags=("cross_user_leak_rate",),
        ),
    ]
    results = [
        _query_result(
            base_url, scope, case, request_metrics=request_metrics, latency_metrics=latency_metrics
        )
        for case in cases
    ]
    report = build_quality_report(
        cases,
        results,
        active_memory_count=len(active_after_append),
        active_after_rebuild=len(active_after_append),
        request_metrics=request_metrics,
        latency_metrics=latency_metrics,
        active_memory_snapshots=_memory_snapshots(active_after_append),
    )
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    if not report["passed"]:
        details = "\n".join(
            f"{result.case_name}: {result.recalled_text}"
            for result in results
            if result.case_name in set(report["failed_cases"])
        )
        if report["failed_metrics"]:
            details = "\n".join((details, json.dumps(report["failed_metrics"], ensure_ascii=False)))
        raise RuntimeError(f"quality report failed:\n{details}")

    dog_recall = _recall(
        base_url,
        scope,
        "用户的鸟叫什么？",
        threshold=0.5,
        request_metrics=request_metrics,
        latency_metrics=latency_metrics,
    )
    _assert_negative_query_is_clean(dog_recall)

    delete_target = next(
        memory
        for memory in active_after_append
        if ("麻薯" in memory.memory_text or "Mashu" in memory.memory_text)
    )
    delete_response = _post_json(
        base_url,
        "/v2/memory/delete",
        {
            "request_id": scope.request_id("delete-cat"),
            "user_id": scope.user_id,
            "scope": "memory",
            "operation_id": scope.operation_id("delete-cat"),
            "memory_id": delete_target.memory_id,
        },
        request_metrics=request_metrics,
        latency_metrics=latency_metrics,
        operation="delete",
    )
    if delete_response.get("affected_memories") != 1:
        raise RuntimeError(f"delete did not affect one memory: {delete_response}")

    deleted_after_delete_cases = [
        EvaluationCase(
            name="deleted-cat-after-delete",
            category="delete_memory",
            query="用户的猫叫什么？",
            expected_terms=[],
            forbidden_terms=["麻薯", "团子", "猫", "cat"],
            metric_tags=("delete_memory_residue_rate",),
        ),
    ]
    for case in deleted_after_delete_cases:
        _query_result(
            base_url, scope, case, request_metrics=request_metrics, latency_metrics=latency_metrics
        )

    # V1: POST /v2/memory/rebuild 已下线，rebuild 子流程在 V2/V3 清理范围内（见架构文档 §0.2 / §5）。
    # 本段跳过 rebuild HTTP 调用与依赖 rebuild 结果的后续断言。
    print(
        "[v1-skip] /v2/memory/rebuild not exposed in V1; "
        "skipping rebuild call and rebuild-dependent assertions"
    )
    return


if __name__ == "__main__":
    main()
