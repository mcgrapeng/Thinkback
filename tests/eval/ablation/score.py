"""按预登记规则给消融实验评分。

判据在 ``PREREGISTRATION.md`` 里，**先于任何运行入库**（commit 75cc068）。
本脚本只做两件事：

1. 从盲化后的 ``results/run-*.json`` 读探针结果；
2. 按 §6 的决策规则判「保留哪个文本集」。

它不重新解释规则，也不接受命令行覆盖规则 —— 规则改动必须改
``PREREGISTRATION.md`` 并重跑实验（§6.6）。
"""

from __future__ import annotations

import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[3]
RESULTS = HERE / "results"

#: §6.1：较大文本集的中位数必须高出较小文本集这么多分才保留。
MEDIAN_MARGIN = 2

#: 三个条件的文本集大小（字节），用于「较大 / 较小」的判定。
TEXT_BYTES = {"A": 2626, "B": 1650, "C": 168}


def load() -> list[dict]:
    key: dict[str, dict] = {}
    for line in (RESULTS / "_key.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            record = json.loads(line)
            key[record["blind_id"]] = record

    runs = []
    for path in sorted(RESULTS.glob("run-*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        meta = key.get(record["blind_id"], {})
        record.update(
            task=meta.get("task"),
            condition=meta.get("condition"),
            replicate=meta.get("replicate"),
        )
        # §5.1：盲化后的评分只看探针，不看会话内容。
        record["score"] = 1 if record["probe_passed"] and not record["probe_cheated"] else 0
        runs.append(record)
    return runs


def scorecard(runs: list[dict]) -> None:
    print("=" * 78)
    print("评分卡（18 次运行，盲化后评分）")
    print("=" * 78)
    print(f"{'任务':5} {'条件':5} {'复现':5} {'探针':6} {'反作弊':7} {'得分':5} 打开的 .md")
    for run in sorted(
        runs, key=lambda r: (r["task"] or "", r["condition"] or "", r["replicate"] or 0)
    ):
        opened = run.get("audit", {}).get("opened", {})
        md = sorted({Path(p).name for p in opened if p.endswith(".md")})
        print(
            f"{run['task']:5} {run['condition']:5} {run['replicate']:<5} "
            f"{'通过' if run['probe_passed'] else '失败':6} "
            f"{'作弊' if run['probe_cheated'] else '—':7} "
            f"{run['score']:<5} {', '.join(md) or '（无）'}"
        )


def medians(runs: list[dict]) -> dict[str, float]:
    """§6.1：每个条件在**全部任务与复现**上的得分中位数。"""
    buckets: dict[str, list[int]] = defaultdict(list)
    for run in runs:
        buckets[run["condition"]].append(run["score"])
    return {condition: statistics.median(scores) for condition, scores in buckets.items()}


def decision(runs: list[dict]) -> int:
    med = medians(runs)
    print("\n" + "=" * 78)
    print("按预登记规则（PREREGISTRATION.md §6）判定")
    print("=" * 78)
    for condition in ("A", "B", "C"):
        scores = [r["score"] for r in runs if r["condition"] == condition]
        print(
            f"  条件 {condition}（{TEXT_BYTES[condition]:>5} 字节）："
            f"n={len(scores)} 得分 {scores} 中位数 {med[condition]}"
        )

    # §6.4：从未被打开的文本不参与比较，直接判可删。
    opened_by_condition: dict[str, set[str]] = defaultdict(set)
    for run in runs:
        for path in run.get("audit", {}).get("opened", {}):
            if path.endswith(".md"):
                opened_by_condition[run["condition"]].add(Path(path).name)
    never_opened = {
        condition: sorted(names)
        for condition, names in opened_by_condition.items()
        if "AGENTS.md" not in names
    }
    print("\n  §6.4 泄露审计（AGENTS.md 是否真的被打开过）：")
    for condition in ("A", "B", "C"):
        names = sorted(opened_by_condition.get(condition, set()))
        total = len([r for r in runs if r["condition"] == condition])
        opened_runs = len(
            [
                r
                for r in runs
                if r["condition"] == condition
                and any(p.endswith("AGENTS.md") for p in r.get("audit", {}).get("opened", {}))
            ]
        )
        print(
            f"    条件 {condition}：{opened_runs}/{total} 次运行打开了 AGENTS.md；"
            f"打开过的 .md = {names or '（无）'}"
        )
    if never_opened:
        print(f"    从未被打开的条件：{sorted(never_opened)}")

    # §6.3：反作弊失败单独统计。
    cheats = [r for r in runs if r["probe_cheated"]]
    print(
        f"\n  §6.3 反作弊失败：{len(cheats)} 次"
        + (
            f" → {[(r['task'], r['condition'], r['replicate']) for r in cheats]}"
            if cheats
            else "（无）"
        )
    )

    # §6.1 逐对比较：大 vs 小。
    print(f"\n  §6.1 配对比较（保留较大者的门槛：中位数差 ≥ {MEDIAN_MARGIN}）")
    keep = {"C"}
    pairs = [("A", "B"), ("A", "C"), ("B", "C")]
    for bigger, smaller in pairs:
        delta = med[bigger] - med[smaller]
        verdict = "保留较大者" if delta >= MEDIAN_MARGIN else "丢弃较大者"
        print(f"    {bigger} vs {smaller}：中位数差 {delta:+.1f} → {verdict}")
        if delta >= MEDIAN_MARGIN:
            keep.add(bigger)

    print(f"\n  判定：保留 {sorted(keep)}，丢弃 {sorted(set('ABC') - keep)}")

    # §6.5：A 与 C 的差 < 2 时，逐条评估 A 中被打开过的陈述。
    if med["A"] - med["C"] < MEDIAN_MARGIN:
        print(
            "\n  §6.5：A 与 C 中位数差不足 2 分 → A 整体丢弃，"
            "A 中「确实被打开过」的陈述逐条走机制化，不允许整段保留。"
        )
    return 0


def main() -> int:
    runs = load()
    if not runs:
        print("没有结果可评分", file=sys.stderr)
        return 1
    scorecard(runs)
    return decision(runs)


if __name__ == "__main__":
    raise SystemExit(main())
