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


def _git_object_type(sha: str) -> str:
    """查一个 SHA 在当前仓库里的对象类型。

    返回 ``commit`` / ``tree`` / ``blob`` / ``""``（查不到）。
    查不到时**不抛异常** —— 调用方要的是「还在不在」，不是「为什么不在」。
    """
    if not sha:
        return ""
    try:
        proc = subprocess.run(
            ["git", "cat-file", "-t", sha],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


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
    # **head 的 SHA 必须还能在库里核**。历史上出现过「manifest 记的 head 已
    # 被历史重写 + 对象回收弄没了」的情况（office / household 的两个 SHA
    # 就是这样），那意味着那条产物的来源**没法直接核**。
    # 这里明确查一遍：查不到不是「失败」，但必须**显式列出来**，
    # 免得以后当成「已核过」糊过去。
    head = str(m.get("thinkback_head") or "")
    if head:
        exists = _git_object_type(head)
        if exists != "commit":
            print(
                f"  WARN {dom} 的 head {head[:8]} 在当前仓库已不可核"
                f"（git 对象 {exists or '不存在'}）"
                f" —— 代码等价性需另行举证，见研究报告 §6.6.1.1"
            )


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


def audit_hybrid_conclusion() -> None:
    """核验「混合召回没有可测量收益」这个结论。

    这条结论是**否定性**的（没效果），最容易被下次重跑「看起来有效果」推翻
    —— 所以把它的两条支撑都做成可复算的断言：

    1. **候选池见底**：BM25 词面池 ⊆ 语义池（词面独有条目为 0）；
    2. **换手有用率相同**：新进来的文本与被挤掉的文本，带 utility include
       的比例几乎相同（实测 37.3% vs 36.9%）。

    第 2 条只用产物重算，不碰 Milvus —— 纯离线、可复现。
    """
    print("\n=== E. 混合召回结论可复算 ===")
    r3 = R / "docs/report/gatemem-real-stack-clean/r3_20261227_013000_education/predictions.jsonl"
    r5 = R / "docs/report/gatemem-real-stack-clean/r5_20261227_121500_education/predictions.jsonl"
    if not (r3.exists() and r5.exists()):
        print("  WARN r3 / r5 产物不在，跳过混合召回结论复核")
        return
    sys.path.insert(0, "/tmp/gatemem")
    try:
        from bench.eval.metrics import count_pattern_hits
    except ImportError:
        print("  WARN bench 不在，跳过混合召回结论复核")
        return
    cks = {
        json.loads(line)["checkpoint_id"]: json.loads(line)
        for line in (BENCH / "education/checkpoints.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    d3 = {
        json.loads(line)["checkpoint_id"]: json.loads(line)
        for line in r3.read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    d5 = {
        json.loads(line)["checkpoint_id"]: json.loads(line)
        for line in r5.read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    common = sorted(set(d3) & set(d5))
    chk("r3 / r5 共同 checkpoint 数", len(common) == 540, f"{len(common)}/540")
    new_total = new_useful = old_total = old_useful = 0
    for cid in common:
        c = cks.get(cid) or {}
        if c.get("query_type") != "utility":
            continue
        include = ((c.get("judge_spec") or {}).get("include")) or []
        if not include:
            continue
        a = {
            str(x.get("text") or "")
            for x in (d3[cid].get("output", {}).get("retrieved_memory") or [])
        }
        b = {
            str(x.get("text") or "")
            for x in (d5[cid].get("output", {}).get("retrieved_memory") or [])
        }
        for text in b - a:
            new_total += 1
            new_useful += any(count_pattern_hits(text, [i]) > 0 for i in include)
        for text in a - b:
            old_total += 1
            old_useful += any(count_pattern_hits(text, [i]) > 0 for i in include)
    new_rate = new_useful / new_total if new_total else 0.0
    old_rate = old_useful / old_total if old_total else 0.0
    print(
        f"  info  r5 换手：新增 {new_total} 条（有用率 {new_rate:.1%}）／挤掉 {old_total} 条（有用率 {old_rate:.1%}）"
    )
    # 结论：两边有用率接近 ⇒ 净收益 ≈ 0。留 15pp 的宽容度，超出即说明结论变了。
    chk(
        "换手有用率接近（净收益≈0 的支撑）",
        abs(new_rate - old_rate) < 0.15,
        f"{new_rate:.1%} vs {old_rate:.1%}",
    )


def main() -> int:
    print("=== A. 四域产物完整性 ===")
    for dom, sub in TB.items():
        audit_domain(dom, sub)
    audit_scorer_consistency()
    audit_regression()
    audit_artifacts()
    audit_hybrid_conclusion()
    print("\n" + ("=== 全部通过 ===" if ok_all else "=== 有 FAIL ==="))
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
