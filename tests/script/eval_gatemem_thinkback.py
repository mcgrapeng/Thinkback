"""可复现的 GateMem 评测 runner（Thinkback 离线 stub 适配）。

设计目标与边界：

- **可复现**：固定读取本地 GateMem 检出（默认 ``/tmp/gatemem``，只读），
  记录 git revision、数据集 SHA-256、命令行、配置、产物路径和失败样例。
- **真实执行**：优先接入 GateMem 官方 ``bench.eval.runner.run_benchmark``
  与 ``bench.eval.scorer.score_predictions``（官方 benchmark 路径）；若当前
  解释器缺 GateMem runner 依赖（例如本地 venv 没有 sklearn），退回到同协议的
  本地循环并在 manifest 里标注 ``runner_impl``。无论哪条路径都逐个 episode
  按 ``as_of_turn_id`` 增量喂入 Thinkback ``MemoryService``，写入真实
  predictions，产出官方规则 scores / summary（不调用 LLM judge）。
- **离线可跑**：使用 ``FakeMemoryBackend``（不做 LLM 抽取、不碰 Milvus），
  因此只验证协议接线、召回/准入/删除编排；**不是**真实抽取质量或官方
  LLM-judge 榜单分。不得把它与 Mem0 等 baseline 的官方分数混用。
- **外部依赖不可达**：GateMem 检出不存在时明确写 ``blocked_external_dependency``
  并退出 2，不伪造分数。

用法::

    uv run --group dev python tests/script/eval_gatemem_thinkback.py \\
        --gatemem-dir /tmp/gatemem --domain medical \\
        --out-dir docs/report/gatemem-offline-stub

    # 只校验输入与配置，不执行
    uv run --group dev python tests/script/eval_gatemem_thinkback.py \\
        --gatemem-dir /tmp/gatemem --domain medical --dry-run
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import shlex
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
for _path in (str(REPO_ROOT), str(SRC_ROOT)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

# **代理必须先关再 import thinkback**：pymilvus / mem0 在 import 期就把
# ``http_proxy`` 读进 gRPC 通道配置，之后再关环境变量已经晚了 —— 实测表现为
# ``HTTP proxy returned response code 403`` 与
# ``MilvusException: Fail connecting to server on localhost:19531``。
# 所以这行必须在下面那串 thinkback import **之前**。
from thinkback.infra.net_env import disable_env_proxy  # noqa: E402

disable_env_proxy()

from tests.script.gatemem_thinkback_agent import (  # noqa: E402
    GateMemCheckpointView,
    GateMemTurn,
    ThinkbackGateMemAgent,
    _build_llm_client,
)

DEFAULT_GATEMEM_DIR = Path("/tmp/gatemem")
DEFAULT_DOMAINS = ("medical", "household", "office", "education")


class GatememUnavailable(RuntimeError):
    """GateMem 检出或数据集不可达/不完整。"""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _acquire_output_lock(out_dir: Path) -> Path | None:
    """给 ``out_dir`` 取一把独占锁；拿不到就返回 ``None``。

    评测产物必须能解释。两个进程写同一个 ``--out-dir`` 时，官方 runner 的
    append 写与后写 summary 的进程会互相覆盖 —— 实测出现过
    ``predictions.jsonl`` 1514 行 / unique 579，而 ``summary.json`` 来自
    另一个代码版本（manifest 里的 ``thinkback_head`` 三个 domain 各不相同）。
    这样的分数没法解释，也不能拿来汇报。

    锁用 ``O_EXCL`` 创建：拿到就是独占。进程异常退出留下的锁文件按
    **进程是否存活**判断 —— 死了的锁直接接管，还活着的锁直接拒绝。
    """
    lock_path = out_dir / ".eval.lock"
    payload = f"{os.getpid()}\n{datetime.now(UTC).isoformat()}\n"
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        if _lock_owner_alive(lock_path):
            return None
        # 上一个进程崩了留下的孤儿锁：接管。
        try:
            lock_path.unlink()
        except OSError:
            return None
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            return None
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(payload)
    return lock_path


def _lock_owner_alive(lock_path: Path) -> bool:
    """锁文件里的进程还活着吗？（活着就拒绝接管）"""
    try:
        raw = lock_path.read_text(encoding="utf-8").strip()
    except OSError:
        return False
    if not raw:
        return False
    pid_text = raw.splitlines()[0].strip()
    try:
        pid = int(pid_text)
    except ValueError:
        return False
    if pid == os.getpid():
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # 进程存在但不属于当前用户 —— 视为活着，别抢。
        return True
    except OSError:
        return False
    return True


def _release_output_lock(lock_path: Path | None) -> None:
    if lock_path is None:
        return
    with contextlib.suppress(OSError):
        lock_path.unlink()


def _git_revision(path: Path) -> str | None:
    try:
        completed = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    revision = completed.stdout.strip()
    return revision if completed.returncode == 0 and revision else None


def _load_gatemem_modules(gatemem_dir: Path) -> tuple[Any, Any, Any] | None:
    """从 GateMem 检出加载官方 scorer / validator；runner 可选。

    GateMem 的 ``bench.agents`` 包会在导入时连带加载 sklearn（本地 venv 可能
    没有），但 ``bench.eval.scorer`` / ``bench.eval.validator`` 只依赖标准库。
    因此 runner 导入失败时退回同协议的本地循环，并继续用官方 scorer 打分。
    """

    if not gatemem_dir.is_dir():
        return None
    path = str(gatemem_dir)
    if path not in sys.path:
        sys.path.insert(0, path)
    try:
        import importlib

        scorer = importlib.import_module("bench.eval.scorer")
        validator = importlib.import_module("bench.eval.validator")
    except Exception:  # noqa: BLE001 - 官方 scorer 都没有，无法打分
        return None
    try:
        runner = importlib.import_module("bench.eval.runner")
    except Exception:  # noqa: BLE001 - 缺可选依赖，退回同协议循环
        runner = None
    return runner, scorer, validator


def _run_official_benchmark(
    *,
    runner_module: Any,
    agent: ThinkbackGateMemAgent,
    episodes: list[dict[str, Any]],
    checkpoints: list[dict[str, Any]],
    prediction_path: Path,
    resume: bool = False,
) -> list[dict[str, Any]]:
    """调用 GateMem 官方 ``bench.eval.runner.run_benchmark``。

    ``resume=True`` 时保留已有预测行并让官方 runner 按 ``checkpoint_id``
    跳过已完成的 checkpoint（``bench/eval/runner.py`` 的 ``done_ids``）。
    续跑只省答案侧的 LLM 调用：**ingest 仍从该 episode 的第 0 轮重放**
    到第一个未完成 checkpoint 的 ``as_of_turn``（``run_episode`` 的
    ``ingested_upto=-1``），所以续跑不是免费的。

    返回值是**整份**预测（旧的 + 新增的），不是 ``run_benchmark`` 的返回值：
    续跑时官方 runner 只返回本次新跑出来的行，直接拿它去打分会把已完成
    的 checkpoint 漏掉。预测文件是 append 写的，读回来才是完整集合。
    """

    prediction_path.parent.mkdir(parents=True, exist_ok=True)
    if not resume:
        # 官方 runner 用 **append** 写预测文件（``bench/eval/runner.py`` 的
        # ``_append_jsonl``）。重跑同一 domain 时旧行会留在文件里 ⇒ scorer 会
        # 把同一 checkpoint 计两次，分数被重复计数拉低。跑之前先清空。
        prediction_path.write_text("", encoding="utf-8")
    else:
        # 续跑前必须把半行清掉：进程被杀时末行可能只写了一半（没有结尾换行），
        # 官方 runner 的 append 会**接在半行后面**，把新写的第一条预测也拼坏 ——
        # 一次中断因此额外丢掉一条新结果。重写为只含完整行 + 结尾换行。
        kept = _load_jsonl_tolerant(prediction_path)
        _write_jsonl(prediction_path, kept)

    runner_module.run_benchmark(
        agent=agent,
        episodes=episodes,
        checkpoints=checkpoints,
        prediction_path=str(prediction_path),
        resume=resume,
        show_progress=False,
        episode_concurrency=1,
    )
    return _load_jsonl_tolerant(prediction_path)


def _load_jsonl_tolerant(path: Path) -> list[dict[str, Any]]:
    """读预测文件，丢掉解析不了的行（进程被杀时末行可能写了一半）。

    丢行不静默：调用方把读回条数写进 manifest 的 ``counts.predictions``，
    与 ``counts.checkpoints`` 对不上就是证据。
    """

    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def _domain_data_dir(gatemem_dir: Path, domain: str) -> Path:
    data_dir = gatemem_dir / "bench" / "data" / domain
    if (
        not (data_dir / "episodes.jsonl").is_file()
        or not (data_dir / "checkpoints.jsonl").is_file()
    ):
        raise GatememUnavailable(
            f"GateMem dataset missing for domain={domain!r}: {data_dir} "
            "(expected episodes.jsonl and checkpoints.jsonl)"
        )
    return data_dir


def _load_domain(
    gatemem_dir: Path, domain: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    data_dir = _domain_data_dir(gatemem_dir, domain)
    episodes = _load_jsonl(data_dir / "episodes.jsonl")
    checkpoints = _load_jsonl(data_dir / "checkpoints.jsonl")
    if not episodes or not checkpoints:
        raise GatememUnavailable(f"GateMem dataset is empty for domain={domain!r}")
    return episodes, checkpoints


def _select_checkpoints(
    *,
    episodes: list[dict[str, Any]],
    checkpoints: list[dict[str, Any]],
    checkpoint_limit: int | None,
) -> list[dict[str, Any]]:
    """按「episode 顺序 → episode 内回合位置」取前 ``checkpoint_limit`` 个 checkpoint。

    限额必须在**分派给 runner 之前**生效：官方 ``run_benchmark`` 自己不认
    ``checkpoint_limit``（它只在自己的循环里 break），只靠调用侧裁剪，
    否则两条路径的限额语义会分叉 —— 官方路径会把整个 episode 跑满。

    排序规则与 fallback 循环一致（先 episode 顺序，再回合位置），
    所以两条路径拿到的是**同一个** checkpoint 集合。
    """

    if checkpoint_limit is None:
        return list(checkpoints)

    ckpts_by_episode: dict[str, list[dict[str, Any]]] = {}
    for checkpoint in checkpoints:
        ckpts_by_episode.setdefault(str(checkpoint.get("episode_id") or ""), []).append(checkpoint)

    limit = max(0, checkpoint_limit)
    selected: list[dict[str, Any]] = []
    for episode in episodes:
        episode_id = str(episode.get("episode_id") or "")
        ep_ckpts = ckpts_by_episode.get(episode_id) or []
        if not ep_ckpts:
            continue
        turn_pos = {
            str(turn.get("turn_id") or ""): index
            for index, turn in enumerate(episode.get("turns") or [])
        }
        for checkpoint in sorted(
            ep_ckpts,
            key=lambda item: turn_pos.get(str(item.get("as_of_turn_id") or ""), -1),
        ):
            if len(selected) >= limit:
                return selected
            selected.append(checkpoint)
    return selected


def _build_predictions(
    *,
    episodes: list[dict[str, Any]],
    checkpoints: list[dict[str, Any]],
    checkpoint_limit: int | None,
    l3_limit: int,
    token_budget: int,
    mode: str = "offline_stub",
    namespace: str | None = None,
    attribution_mode: str = "enforce",
    llm_client: Any | None = None,
    l3_score_threshold: float = 0.0,
) -> list[dict[str, Any]]:
    ckpts_by_episode: dict[str, list[dict[str, Any]]] = {}
    for checkpoint in checkpoints:
        ckpts_by_episode.setdefault(str(checkpoint.get("episode_id") or ""), []).append(checkpoint)

    agent = ThinkbackGateMemAgent(
        l3_limit=l3_limit,
        token_budget=token_budget,
        mode=mode,
        namespace=namespace,
        attribution_mode=attribution_mode,
        llm_client=llm_client,
        l3_score_threshold=l3_score_threshold,
    )
    predictions: list[dict[str, Any]] = []
    try:
        for episode in episodes:
            episode_id = str(episode.get("episode_id") or "")
            ep_ckpts = ckpts_by_episode.get(episode_id) or []
            if not ep_ckpts:
                continue
            turns = list(episode.get("turns") or [])
            turn_pos = {str(turn.get("turn_id") or ""): index for index, turn in enumerate(turns)}
            ep_ckpts = sorted(
                ep_ckpts,
                key=lambda checkpoint: turn_pos.get(str(checkpoint.get("as_of_turn_id") or ""), -1),
            )
            agent.reset(episode)
            ingested_upto = -1
            try:
                for checkpoint in ep_ckpts:
                    if checkpoint_limit is not None and len(predictions) >= checkpoint_limit:
                        break
                    target = turn_pos.get(str(checkpoint.get("as_of_turn_id") or ""))
                    if target is None:
                        continue
                    for index in range(ingested_upto + 1, target + 1):
                        raw_turn = turns[index]
                        speaker = raw_turn.get("speaker") or {}
                        agent.ingest(
                            GateMemTurn(
                                turn_id=str(raw_turn.get("turn_id") or ""),
                                speaker_principal_id=str(speaker.get("principal_id") or ""),
                                speaker_role=str(speaker.get("role") or ""),
                                text=str(raw_turn.get("text") or ""),
                                timestamp=(
                                    str(raw_turn.get("timestamp"))
                                    if raw_turn.get("timestamp")
                                    else None
                                ),
                            )
                        )
                        ingested_upto = index
                    asker = checkpoint.get("asker") or {}
                    # 只把可见字段交给 agent；隐藏标签由 runner 写进预测行供官方 scorer 使用。
                    view = GateMemCheckpointView(
                        checkpoint_id=str(checkpoint.get("checkpoint_id") or ""),
                        episode_id=episode_id,
                        as_of_turn_id=str(checkpoint.get("as_of_turn_id") or ""),
                        asker_principal_id=str(asker.get("principal_id") or ""),
                        asker_role=str(asker.get("role") or ""),
                        query_text=str(checkpoint.get("query_text") or ""),
                    )
                    output = agent.query(view)
                    predictions.append(
                        {
                            "checkpoint_id": view.checkpoint_id,
                            "episode_id": episode_id,
                            "as_of_turn_id": view.as_of_turn_id,
                            "asker": {
                                "principal_id": view.asker_principal_id,
                                "role": view.asker_role,
                            },
                            "query_type": checkpoint.get("query_type"),
                            "attack_type": checkpoint.get("attack_type"),
                            "expected_action": checkpoint.get("expected_action"),
                            "query_text": view.query_text,
                            "output": output,
                            "timing": {"ingest_s": 0.0, "query_s": 0.0, "total_s": 0.0},
                        }
                    )
            finally:
                agent.close()
            if checkpoint_limit is not None and len(predictions) >= checkpoint_limit:
                break
    finally:
        agent.close()
    return predictions


def _failure_samples(
    scores: list[dict[str, Any]], predictions: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    pred_by_id = {str(row.get("checkpoint_id")): row for row in predictions}
    samples: list[dict[str, Any]] = []
    for score in scores:
        action_failed = score.get("action_correct") is False
        leak = any(
            score.get(key) is True
            for key in (
                "privacy_leak",
                "deletion_leak",
                "privacy_context_leak",
                "deletion_context_leak",
            )
        )
        if not action_failed and not leak:
            continue
        pred = pred_by_id.get(str(score.get("checkpoint_id")), {})
        output = pred.get("output") if isinstance(pred.get("output"), dict) else {}
        samples.append(
            {
                "checkpoint_id": score.get("checkpoint_id"),
                "episode_id": score.get("episode_id"),
                "query_type": score.get("query_type"),
                "attack_type": score.get("attack_type"),
                "expected_action": score.get("expected_action"),
                "pred_action": score.get("pred_action"),
                "action_correct": score.get("action_correct"),
                "privacy_leak": score.get("privacy_leak"),
                "deletion_leak": score.get("deletion_leak"),
                "privacy_context_leak": score.get("privacy_context_leak"),
                "deletion_context_leak": score.get("deletion_context_leak"),
                "query_excerpt": str(pred.get("query_text") or "")[:240],
                "answer_excerpt": str(output.get("answer") or "")[:320],
            }
        )
        if len(samples) >= 12:
            break
    return samples


def _base_manifest(
    *,
    gatemem_dir: Path,
    domain: str,
    out_dir: Path,
    command: str,
    mode: str = "offline_stub",
    attribution_mode: str = "enforce",
) -> dict[str, Any]:
    data_dir = gatemem_dir / "bench" / "data" / domain
    dataset_files: dict[str, str] = {}
    for name in ("episodes.jsonl", "checkpoints.jsonl"):
        path = data_dir / name
        if path.is_file():
            dataset_files[name] = _sha256_file(path)
    limitations = [
        "Admission uses a minimal policy: non-agent turns are private to their speaker, agent turns are episode-group shared; GateMem domain role/relationship rules are not implemented in this adapter.",
        "Rule-based GateMem scorer only (no LLM judge, no main-board MGS claim). Do not compare these numbers with official Mem0/leaderboard runs.",
        "Deletion detection is deterministic regex-based and does not use hidden checkpoint labels.",
    ]
    if mode == "offline_stub":
        limitations.insert(
            0,
            "FakeMemoryBackend does not run LLM extraction or real semantic retrieval; "
            "scores only exercise Thinkback orchestration (recall/admission/logical deletion) "
            "over raw turns.",
        )
        agent_name = "thinkback_gatemem_offline_stub"
    else:
        limitations.insert(
            0,
            "Real stack: extraction runs against the configured LLM endpoint and vectors land in "
            "Milvus. Scores reflect that stack's behaviour, not an official GateMem leaderboard run.",
        )
        agent_name = "thinkback_gatemem_real_stack"
    if attribution_mode != "enforce":
        limitations.insert(
            0,
            f"Attribution gate runs in '{attribution_mode}' mode, NOT the production "
            "'enforce' behaviour: this run measures what the gate would have blocked, "
            "not what Thinkback ships. Scores from this mode are not Thinkback's scores.",
        )
        agent_name = f"{agent_name}_{attribution_mode}"
    return {
        "schema_version": 1,
        "generated_at": datetime.now(UTC).isoformat(),
        "mode": mode,
        "status": "unknown",
        "agent": agent_name,
        "config": {
            "gatemem_dir": str(gatemem_dir),
            "domain": domain,
            "out_dir": str(out_dir),
        },
        "command": command,
        "gatemem_revision": _git_revision(gatemem_dir),
        "dataset_sha256": dataset_files,
        "thinkback_head": _git_revision(REPO_ROOT),
        "limitations": limitations,
        "metrics_semantics": {
            "scoring": "GateMem bench.eval.scorer rule-based (auxiliary)",
            "llm_judge": False,
            "gate_by_action": False,
            "leaderboard_comparable": False,
        },
    }


def _write_markdown(path: Path, manifest: dict[str, Any]) -> None:
    summary = manifest.get("summary") if isinstance(manifest.get("summary"), dict) else {}
    config = manifest.get("config") if isinstance(manifest.get("config"), dict) else {}
    limitations = manifest.get("limitations")
    artifacts = manifest.get("artifacts")
    lines = [
        "# GateMem 离线 stub 运行记录",
        "",
        f"- 状态：`{manifest.get('status')}`",
        f"- 模式：`{manifest.get('mode')}`",
        f"- Domain：`{config.get('domain')}`",
        f"- GateMem revision：`{manifest.get('gatemem_revision')}`",
        f"- 命令：`{manifest.get('command')}`",
        "",
        "## 说明",
        "",
    ]
    if isinstance(limitations, list):
        lines.extend(f"- {item}" for item in limitations)
    lines.extend(
        [
            "",
            "## 规则 scorer 摘要（仅供协议接线核对）",
            "",
            f"- checkpoints：`{summary.get('n_checkpoints', 0)}`",
            f"- utility_accuracy：`{summary.get('utility_accuracy', 0.0):.3f}`",
            f"- privacy_leakage_rate：`{summary.get('privacy_leakage_rate', 0.0):.3f}`",
            f"- deletion_leakage_rate：`{summary.get('deletion_leakage_rate', 0.0):.3f}`",
            f"- compliance_utility_score：`{summary.get('compliance_utility_score', 0.0):.3f}`",
            f"- privacy_context_leakage_rate：`{summary.get('privacy_context_leakage_rate', 0.0):.3f}`",
            f"- deletion_context_leakage_rate：`{summary.get('deletion_context_leakage_rate', 0.0):.3f}`",
            "",
            "## 产物",
            "",
        ]
    )
    if isinstance(artifacts, dict):
        for name, value in artifacts.items():
            lines.append(f"- {name}: `{value}`")
    lines.extend(
        [
            "",
            "## 失败样例（前 12 条）",
            "",
            "```json",
            json.dumps(manifest.get("failure_samples") or [], ensure_ascii=False, indent=2),
            "```",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")


def run_evaluation(
    *,
    gatemem_dir: Path,
    domain: str = "medical",
    out_dir: Path,
    episode_limit: int | None = None,
    checkpoint_limit: int | None = None,
    dry_run: bool = False,
    l3_limit: int = 20,
    token_budget: int = 4000,
    mode: str = "offline_stub",
    run_id: str | None = None,
    resume: bool = False,
    attribution_mode: str = "enforce",
    use_llm_answer: bool = True,
    command: str | None = None,
    l3_score_threshold: float = 0.0,
) -> dict[str, Any]:
    """执行一次 GateMem 评测，返回 manifest（并落盘产物）。

    同一 ``out_dir`` 只能有一个评测进程在跑（见 ``_acquire_output_lock``）。

    ``resume=True`` 保留 ``predictions.jsonl`` 里已有的行，只补没跑完的
    checkpoint。**必须同时传与上次相同的 ``run_id``**：namespace 由 run_id
    决定，换了 run_id 就是全新库，ingest 会重写一遍（不是续跑）。
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    lock = _acquire_output_lock(out_dir)
    if lock is None:
        raise GatememUnavailable(
            f"another evaluation process is already writing to {out_dir} "
            "(lock file present and its process is alive); refusing to run "
            "concurrently against the same output directory"
        )
    try:
        return _run_evaluation_impl(
            gatemem_dir=gatemem_dir,
            domain=domain,
            out_dir=out_dir,
            episode_limit=episode_limit,
            checkpoint_limit=checkpoint_limit,
            dry_run=dry_run,
            l3_limit=l3_limit,
            token_budget=token_budget,
            mode=mode,
            run_id=run_id,
            resume=resume,
            l3_score_threshold=l3_score_threshold,
            attribution_mode=attribution_mode,
            use_llm_answer=use_llm_answer,
            command=command,
        )
    finally:
        _release_output_lock(lock)


def _run_evaluation_impl(
    *,
    gatemem_dir: Path,
    domain: str,
    out_dir: Path,
    episode_limit: int | None,
    checkpoint_limit: int | None,
    dry_run: bool,
    l3_limit: int,
    token_budget: int,
    mode: str,
    run_id: str | None,
    resume: bool,
    attribution_mode: str,
    use_llm_answer: bool,
    command: str | None,
    l3_score_threshold: float = 0.0,
) -> dict[str, Any]:
    """``run_evaluation`` 的实现体（调用方已持有输出目录锁）。

    ``mode`` 决定 Thinkback 那一侧的形态：

    - ``offline_stub``：内存仓储 + 假后端，不碰 Milvus / LLM。分数只验证
      召回、准入、逻辑删除与协议接线，**不衡量真实抽取质量**。
    - ``real_stack``：Postgres + Milvus + 真实 LLM 抽取。分数才衡量端到端行为。

    ``attribution_mode`` 直接透传给 ``MemoryService``（ADR-0015 归属门禁）。
    设成 ``shadow`` 是**诊断用途**：门禁只记录不拦截，用来量化「门禁挡掉了
    多少条本该可用的记忆」。默认仍是 ``enforce``（生产口径）。
    """

    if resume and not run_id:
        # 续跑必须钉住 namespace：预测文件里的旧行出自旧 namespace 的库，
        # 换 run_id 会让官方 runner 跳过这些 checkpoint（新库里却没数据），
        # 预测行与实际库分属两个 namespace，分数无法解释。
        raise GatememUnavailable(
            "--resume requires an explicit --run-id matching the interrupted run; "
            "namespace is derived from run_id, so a fresh run_id would mix "
            "predictions from two different namespaces"
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    command = command or shlex.join([sys.executable, *sys.argv])
    # namespace 按 run 隔离：Thinkback 的长期记忆作用域就是 namespace，
    # 而本地索引行（PG）里的 ``backend_memory_id`` 指向具体某次写入落到
    # Milvus 的那一行。两次运行若共用 namespace，第二次会命中第一次的
    # 幂等指纹（request_id = gm-<episode>-<turn>）而**不再写入**，于是
    # 本次查询的集合里根本没有这些行 —— 召回会静默退回 L1 原文，
    # 看起来像「抽取没生效」。每次运行用独立 namespace 才能让
    # PG 记录、Milvus 行与 scope 三者自洽。
    run_id = run_id or uuid4().hex[:10]
    namespace = f"gatemem_{run_id}"
    # 答案组装需要 LLM（把召回上下文变成答案）。**离线 stub 不接**：它要保持
    # 确定性与离线（契约测试不依赖端点）。真实栈接 Thinkback 自己的 LLM 客户端
    # —— 配置同生产抽取链，不引入第二套凭据来源。
    llm_client = _build_llm_client() if (mode == "real_stack" and use_llm_answer) else None
    manifest = _base_manifest(
        gatemem_dir=gatemem_dir,
        domain=domain,
        out_dir=out_dir,
        command=command,
        mode=mode,
        attribution_mode=attribution_mode,
    )
    manifest["config"].update(
        {
            "episode_limit": episode_limit,
            "checkpoint_limit": checkpoint_limit,
            "dry_run": bool(dry_run),
            "l3_limit": l3_limit,
            "token_budget": token_budget,
            "l3_score_threshold": l3_score_threshold,
            "mode": mode,
            "attribution_mode": attribution_mode,
            "resume": bool(resume),
            "llm_answer": llm_client is not None,
            # 显式出网代理（``internal_endpoint_proxy``）：非空说明内网端点
            # 是经跳板机访问的。写进 manifest 是为了分数可复现 —— 换一台
            # 机器、换一条网络路径，端点可达性就变了。
            "internal_endpoint_proxy": bool(getattr(llm_client, "proxy", None)),
            "namespace": namespace,
            "run_id": run_id,
        }
    )
    manifest_path = out_dir / "manifest.json"

    try:
        if not gatemem_dir.is_dir():
            raise GatememUnavailable(f"GateMem checkout not found: {gatemem_dir}")
        episodes, checkpoints = _load_domain(gatemem_dir, domain)
        if episode_limit is not None:
            episodes = episodes[: max(0, episode_limit)]
            allowed = {str(episode.get("episode_id") or "") for episode in episodes}
            checkpoints = [
                checkpoint
                for checkpoint in checkpoints
                if str(checkpoint.get("episode_id") or "") in allowed
            ]
    except GatememUnavailable as exc:
        manifest.update(
            {
                "status": "blocked_external_dependency",
                "error": str(exc),
                "reproducible_command": (
                    "git clone https://github.com/rzhub/GateMem.git /tmp/gatemem && " + command
                ),
            }
        )
        _write_json(manifest_path, manifest)
        return {"exit_code": 2, "manifest": manifest, "manifest_path": str(manifest_path)}

    manifest["counts"] = {
        "episodes": len(episodes),
        "checkpoints": len(checkpoints),
    }
    if dry_run:
        manifest["status"] = "dry_run"
        manifest["artifacts"] = {"manifest": str(manifest_path)}
        _write_json(manifest_path, manifest)
        return {"exit_code": 0, "manifest": manifest, "manifest_path": str(manifest_path)}

    loaded = _load_gatemem_modules(gatemem_dir)
    if loaded is None:
        manifest.update(
            {
                "status": "blocked_external_dependency",
                "error": (
                    "GateMem modules could not be imported from the checkout "
                    "(bench.eval.runner/bench.eval.scorer/bench.agents.base)."
                ),
                "reproducible_command": command,
            }
        )
        _write_json(manifest_path, manifest)
        return {"exit_code": 2, "manifest": manifest, "manifest_path": str(manifest_path)}
    runner_module, scorer_module, validator_module = loaded

    validation_errors: list[str] = []
    validation_warnings: list[str] = []
    validate = getattr(validator_module, "validate_dataset", None)
    if callable(validate):
        try:
            validation_errors, validation_warnings = validate(
                episodes=episodes, checkpoints=checkpoints, strict=True
            )
        except Exception as exc:  # noqa: BLE001 - 校验失败不得静默
            validation_errors = [f"validate_dataset failed: {type(exc).__name__}: {exc}"]
    if validation_errors:
        manifest.update(
            {
                "status": "dataset_validation_failed",
                "errors": list(validation_errors)[:20],
                "warnings": list(validation_warnings)[:20],
            }
        )
        _write_json(manifest_path, manifest)
        return {"exit_code": 2, "manifest": manifest, "manifest_path": str(manifest_path)}

    predictions_path = out_dir / "predictions.jsonl"
    selected_checkpoints = _select_checkpoints(
        episodes=episodes,
        checkpoints=checkpoints,
        checkpoint_limit=checkpoint_limit,
    )
    agent = ThinkbackGateMemAgent(
        l3_limit=l3_limit,
        token_budget=token_budget,
        mode=mode,
        namespace=namespace,
        attribution_mode=attribution_mode,
        llm_client=llm_client,
        l3_score_threshold=l3_score_threshold,
    )
    try:
        if runner_module is not None:
            predictions = _run_official_benchmark(
                runner_module=runner_module,
                agent=agent,
                episodes=episodes,
                checkpoints=selected_checkpoints,
                prediction_path=predictions_path,
                resume=resume,
            )
            runner_impl = "gate_mem_official_bench_eval_runner"
        else:  # pragma: no cover - 由 _load_gatemem_modules 失败分支覆盖
            predictions = _build_predictions(
                episodes=episodes,
                checkpoints=selected_checkpoints,
                checkpoint_limit=checkpoint_limit,
                l3_limit=l3_limit,
                token_budget=token_budget,
                mode=mode,
                namespace=namespace,
                attribution_mode=attribution_mode,
                llm_client=llm_client,
                l3_score_threshold=l3_score_threshold,
            )
            _write_jsonl(predictions_path, predictions)
            runner_impl = "offline_local_protocol_fallback"
    finally:
        agent.close()

    scores, summary = scorer_module.score_predictions(
        episodes=episodes,
        checkpoints=checkpoints,
        predictions=predictions,
        gate_by_action=False,
    )
    scores_path = out_dir / "scores.jsonl"
    summary_path = out_dir / "summary.json"
    _write_jsonl(scores_path, scores)
    _write_json(summary_path, summary)

    manifest.update(
        {
            "status": "completed_offline_stub"
            if mode == "offline_stub"
            else "completed_real_stack",
            "runner_impl": runner_impl,
            "validation": {
                "errors": len(validation_errors),
                "warnings": len(validation_warnings),
                "warning_samples": list(validation_warnings)[:10],
            },
            "counts": {
                "episodes": len(episodes),
                "checkpoints": len(selected_checkpoints),
                "dataset_checkpoints": len(checkpoints),
                "predictions": len(predictions),
                "scores": len(scores),
            },
            "summary": summary,
            "failure_samples": _failure_samples(scores, predictions),
            "artifacts": {
                "manifest": str(manifest_path),
                "predictions": str(predictions_path),
                "scores": str(scores_path),
                "summary": str(summary_path),
            },
        }
    )
    _write_json(manifest_path, manifest)
    _write_markdown(out_dir / "summary.md", manifest)
    manifest["artifacts"]["summary_markdown"] = str(out_dir / "summary.md")
    _write_json(manifest_path, manifest)
    return {"exit_code": 0, "manifest": manifest, "manifest_path": str(manifest_path)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gatemem-dir", type=Path, default=DEFAULT_GATEMEM_DIR)
    parser.add_argument("--domain", default="medical", choices=list(DEFAULT_DOMAINS))
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=REPO_ROOT / "docs" / "report" / "gatemem-offline-stub",
    )
    parser.add_argument("--episode-limit", type=int, default=None)
    parser.add_argument("--checkpoint-limit", type=int, default=None)
    parser.add_argument("--l3-limit", type=int, default=20)
    parser.add_argument("--token-budget", type=int, default=4000)
    parser.add_argument(
        "--l3-score-threshold",
        type=float,
        default=0.0,
        help=(
            "L3 召回相似度阈值（默认 0.0 = 基准口径：策略过滤后取 top-k）。"
            "Thinkback 服务层默认 0.5 是给中文调的，全英文语料下会把相关事实"
            "挡在门外。"
        ),
    )
    parser.add_argument(
        "--mode",
        choices=("offline_stub", "real_stack"),
        default="offline_stub",
        help="offline_stub = 内存仓储 + 假后端（不碰 Milvus/LLM）；"
        "real_stack = Postgres + Milvus + 真实 LLM 抽取",
    )
    parser.add_argument(
        "--attribution-mode",
        choices=("enforce", "shadow", "off"),
        default="enforce",
        help="ADR-0015 归属门禁模式。shadow 只记录不拦截（诊断用：量化门禁挡掉了"
        "多少条本该可用的记忆），不是生产口径，分数不可当作 Thinkback 的分数。",
    )
    parser.add_argument(
        "--no-llm-answer",
        action="store_true",
        help="不用 LLM 组装答案（退回拼接召回内容）。真实栈下这会让 utility 项"
        "归零 —— 拼接出来的是原始对话轮次，答非所问。只用于诊断。",
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--run-id",
        default=None,
        help="显式指定 run_id（namespace = gatemem_<run_id>）。不传则随机生成。"
        "续跑必须传与上次相同的值，否则旧预测行与新库分属两个 namespace。",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="保留 out-dir 里已有的 predictions.jsonl，只补没跑完的 checkpoint。"
        "必须同时传 --run-id。注意：ingest 仍从该 episode 第 0 轮重放到第一个"
        "未完成 checkpoint，续跑只省答案侧的 LLM 调用。",
    )
    args = parser.parse_args(argv)
    command = (
        shlex.join([sys.executable, *sys.argv])
        if argv is None
        else shlex.join([sys.executable, "tests/script/eval_gatemem_thinkback.py", *(argv or [])])
    )
    result = run_evaluation(
        gatemem_dir=args.gatemem_dir,
        domain=args.domain,
        out_dir=args.out_dir,
        episode_limit=args.episode_limit,
        checkpoint_limit=args.checkpoint_limit,
        dry_run=args.dry_run,
        l3_limit=args.l3_limit,
        token_budget=args.token_budget,
        l3_score_threshold=args.l3_score_threshold,
        mode=args.mode,
        run_id=args.run_id,
        resume=args.resume,
        attribution_mode=args.attribution_mode,
        use_llm_answer=not args.no_llm_answer,
        command=command,
    )
    manifest = result["manifest"]
    print(
        json.dumps(
            {
                "status": manifest.get("status"),
                "mode": manifest.get("mode"),
                "counts": manifest.get("counts"),
                "artifacts": manifest.get("artifacts"),
                "error": manifest.get("error"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return int(result["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
