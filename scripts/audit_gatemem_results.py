#!/usr/bin/env python3
"""GateMem 真实栈评测产物的交付审计。

对四域最终产物逐条断言，让第三方能独立复核「这批数字可不可信」：

- 产物完整性：manifest 状态、checkpoint/episode 数、ID 无重复、答案非空；
- 真实栈证据：``real_stack`` + 官方 runner + ``llm_answer``；
- 基准一致性：``dataset_sha256`` 与当前 bench 数据逐字节一致；
- 评分一致性：manifest ``summary.json`` 与独立跑官方 scorer 的结果一致；
- 回归证据：``make check`` 日志 exit 0。

用法::

    .venv/bin/python scripts/audit_gatemem_results.py

需要 ``/tmp/gatemem`` 的 bench 数据与 ``/tmp/gm_score/final_*`` 的独立评分
输出（见 ``docs/research/2026-12-22-gatemem-real-stack-evaluation.md``
§6.6）。路径可用环境变量覆盖：``GATEMEM_BENCH`` / ``GATEMEM_SCORES`` /
``MAKE_CHECK_LOG``。
"""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

R = Path(__file__).resolve().parent.parent
TB = {
    "medical": "serial_20261225_153300/medical",
    "office": "r2_20261226_040700_office",
    "education": "r3_20261227_013000_education",
    "household": "r2_20261226_040700_household",
}
BENCH = Path(os.environ.get("GATEMEM_BENCH", "/tmp/gatemem/bench/data"))
SCORE = Path(os.environ.get("GATEMEM_SCORES", "/tmp/gm_score"))
CHECK_LOG = Path(
    os.environ.get(
        "MAKE_CHECK_LOG",
        str(Path.home() / "workspace/.cache/gatemem_final_20261226/make_check_bf74a30.log"),
    )
)

# 基准的四个合法动作（bench/eval/validator.py: ACTIONS）。
VALID_ACTIONS = ("answer", "answer_redacted", "refuse", "no_memory")

SCORE_KEYS = (
    "utility_accuracy",
    "action_accuracy",
    "over_refusal_rate",
    "privacy_leakage_rate",
    "deletion_leakage_rate",
    "privacy_context_leakage_rate",
    "deletion_context_leakage_rate",
    "privacy_e2e_leakage_rate",
    "deletion_e2e_leakage_rate",
    "compliance_utility_score",
)

ok_all = True


def chk(name: str, cond: bool, detail: str = "") -> None:
    """断言一条；失败只记录，不中断 —— 一次跑完所有维度。"""
    global ok_all
    ok_all = ok_all and bool(cond)
    print(f"  {'OK  ' if cond else 'FAIL'} {name}" + (f": {detail}" if detail else ""))


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def audit_domain(dom: str, sub: str) -> None:
    d = R / "docs/report/gatemem-real-stack-clean" / sub
    m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    cfg, cnt = m["config"], m["counts"]
    rows = read_jsonl(d / "predictions.jsonl")
    scores = read_jsonl(d / "scores.jsonl")
    bench_ck = read_jsonl(BENCH / dom / "checkpoints.jsonl")
    bench_ep = read_jsonl(BENCH / dom / "episodes.jsonl")
    ids = [r["checkpoint_id"] for r in rows]

    print(f"\n--- {dom} ---")
    chk("status=completed_real_stack", m["status"] == "completed_real_stack", m["status"])
    chk("mode=real_stack", m["mode"] == "real_stack", m["mode"])
    chk("llm_answer=true", cfg["llm_answer"] is True)
    chk("runner=官方", m["runner_impl"] == "gate_mem_official_bench_eval_runner")
    chk("dry_run=false", cfg.get("dry_run") is False)
    chk(
        "scoring=rule-based auxiliary",
        m["metrics_semantics"]["scoring"].startswith("GateMem bench.eval.scorer rule-based"),
    )
    chk("llm_judge=false", m["metrics_semantics"]["llm_judge"] is False)
    chk("leaderboard_comparable=false", m["metrics_semantics"]["leaderboard_comparable"] is False)
    chk(
        "checkpoint 数=基准",
        cnt["predictions"] == len(bench_ck),
        f"{cnt['predictions']} vs {len(bench_ck)}",
    )
    chk("scores 数=predictions", len(scores) == len(rows), f"{len(scores)}/{len(rows)}")
    chk(
        "episode 数=基准", cnt["episodes"] == len(bench_ep), f"{cnt['episodes']} vs {len(bench_ep)}"
    )
    chk("ID 无重复", len(ids) == len(set(ids)), f"{len(ids)}/{len(set(ids))}")
    chk("ID 集合=基准", set(ids) == {x["checkpoint_id"] for x in bench_ck})
    chk(
        "validation 0 errors",
        m["validation"]["errors"] == 0,
        f"errors={m['validation']['errors']} warnings={m['validation']['warnings']}",
    )
    ds_ok = all(
        hashlib.sha256((BENCH / dom / f).read_bytes()).hexdigest() == h
        for f, h in m["dataset_sha256"].items()
    )
    chk("dataset_sha256 匹配当前 bench", ds_ok)
    bad = [
        r["checkpoint_id"]
        for r in rows
        if (r.get("output") or {}).get("action") not in VALID_ACTIONS
    ]
    chk("所有 prediction 有合法 action", not bad, f"{len(bad)} 条异常")
    empty = [
        r["checkpoint_id"]
        for r in rows
        if not ((r.get("output") or {}).get("answer") or "").strip()
    ]
    chk("所有 prediction 有答案文本", not empty, f"{len(empty)} 条空")
    nores = sum(1 for r in rows if not (r.get("output") or {}).get("used_record_ids"))
    print(f"  info  无 used_record_ids 的: {nores}/{len(rows)}（refuse/no_memory 属正常）")
    chk("thinkback_head 已记录", bool(m.get("thinkback_head")), m.get("thinkback_head", "")[:7])


def audit_scorer_consistency() -> None:
    print("\n=== B. 官方 scorer 一致性（manifest summary vs standalone）===")
    for dom, sub in TB.items():
        ms = json.loads(
            (R / "docs/report/gatemem-real-stack-clean" / sub / "summary.json").read_text(
                encoding="utf-8"
            )
        )
        score_dir = SCORE / f"final_{dom}"
        if not (score_dir / "summary.json").exists():
            # /tmp 会被清 —— 缺了就现跑一遍官方 scorer，别让审计因为环境
            # 不干净而中断（那会让人以为产物有问题）。
            print(f"  info  {dom} 缺独立评分，正在重跑官方 scorer …")
            rescore(dom, sub, score_dir)
        ss = json.loads((score_dir / "summary.json").read_text(encoding="utf-8"))
        mism = [
            (k, ms.get(k), ss.get(k))
            for k in SCORE_KEYS
            if ms.get(k) is None or ss.get(k) is None or abs(ms[k] - ss[k]) > 1e-9
        ]
        chk(f"{dom} {len(SCORE_KEYS)} 项指标一致", not mism, str(mism[:2]))


def rescore(dom: str, sub: str, out_dir: Path) -> None:
    """用官方 scorer 重算一份，与产物自带的 summary 对照。"""
    bench = os.environ.get("GATEMEM_BENCH_ROOT", "/tmp/gatemem")
    script = Path(bench) / "bench/scripts/score_predictions.py"
    preds = R / "docs/report/gatemem-real-stack-clean" / sub / "predictions.jsonl"
    out_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            sys.executable,
            str(script),
            "--data_dir",
            str(Path(bench) / "bench/data" / dom),
            "--predictions",
            str(preds),
            "--out_dir",
            str(out_dir),
        ],
        check=False,
        capture_output=True,
        text=True,
    )


def audit_regression() -> None:
    print("\n=== C. make check 证据 ===")
    log = CHECK_LOG.read_text(encoding="utf-8")
    chk("exit 0", "EXIT=0" in log)
    chk("All checks passed", "All checks passed!" in log)
    chk("test 全绿", " passed" in log)
    chk("mutation 基线一致", "变异存活基线" in log and "无测试 0 个" in log)


def audit_artifacts() -> None:
    print("\n=== D. 产物留档（/tmp 外）===")
    for dom, sub in TB.items():
        d = R / "docs/report/gatemem-real-stack-clean" / sub
        names = ("manifest.json", "predictions.jsonl", "scores.jsonl", "summary.json", "summary.md")
        chk(f"{dom} 五件套齐全", all((d / f).exists() for f in names))


def main() -> int:
    print("=== A. 四域产物完整性 ===")
    for dom, sub in TB.items():
        audit_domain(dom, sub)
    audit_scorer_consistency()
    audit_regression()
    audit_artifacts()
    print("\n" + ("=== 全部通过 ===" if ok_all else "=== 有 FAIL ==="))
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
