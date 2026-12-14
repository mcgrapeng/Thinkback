"""引擎对比评测：Hindsight vs mem0，同一份中文语料、同一批模型端点。

为什么需要它：接 Hindsight 的理由是「它在引擎层更强」（4 路检索 / 时间感知 /
证据链 / 中文保留）。但那是**读源码 + 读 README** 得到的印象，不是实测。
接入前必须量一次，否则可能把一个更弱的引擎接进来。

测什么：同一批中文半导体语料，分别喂给两个引擎，用同一批查询召回，按
``expected_terms`` 算命中率、按 ``forbidden_terms`` 算误召回率。

口径说明（重要）：
- **两个引擎各自用自己的抽取**。这是引擎能力的核心，不统一抽取 —— 统一
  抽取会抹掉「谁抽得更准」这个差异，而那正是要测的东西。
- 召回阈值**不设**：mem0 的分数在不同查询间不可比（ADR-0003），Hindsight
  的 ``MinScores`` 又是另一套语义。跨引擎比较分数没有意义，只比较
  「固定 top-k 下的命中率」。top-k 取 10（两边一致）。
- 每个 case 用**独立的 bank / scope**，避免上一个 case 的记忆影响下一个。

跑法（需要 LLM / embedding endpoint、PostgreSQL、Milvus、Hindsight 服务）::

    MILVUS_URL=http://localhost:19531 \
    DATABASE_URL=postgres://postgres:pwd@localhost:5432/thinkback \
    THINKBACK_EVAL_HINDSIGHT_URL=http://localhost:8888 \
    .venv/bin/python tests/script/eval_engine_comparison.py

``MILVUS_URL`` 要显式传：``.env`` 里的值指向的是**生产实例的 Milvus**，
而评测必须落到评测集合（``eval_settings`` 会把 collection 指过去，但 Milvus
端点本身也要对）。代理由脚本自己处理（``disable_env_proxy``），不需要在
命令行上 ``env -u``。

退出码 0 = Hindsight 不劣于 mem0（召回命中率不低于 mem0）；非 0 = 有回归。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

# 代理清理必须在模块级调用之前就 import 好：``_prepare_environment()`` 在
# 模块级被调用，而函数体里的名字在调用那一刻就要求已绑定。
from thinkback.infra.net_env import disable_env_proxy

CJK = re.compile(r"[一-鿿]")
# 召回命中的判定：期望词出现在召回文本里即算命中（子串判定，中文无词边界）。
# 与 eval_prompt_ab.py 同口径。
TOP_K = 10
# 命中率地板：低于它说明召回基本没工作，不构成有效对比。
RECALL_FLOOR = 0.60


def _prepare_environment() -> None:
    argv = sys.argv[1:]
    env_file = None
    if "--env-file" in argv:
        index = argv.index("--env-file")
        env_file = argv[index + 1] if index + 1 < len(argv) else None
        if not env_file:
            raise SystemExit("--env-file 需要一个路径")
    load_dotenv(env_file)
    # 内网 endpoint（LLM / embedding / Milvus / Hindsight）不能走环境代理：
    # 代理会把内网直连请求绕出去。必须在 load_dotenv 之后调——``.env`` 里
    # 也可能带代理设置。
    disable_env_proxy()


_prepare_environment()


@dataclass
class EngineResult:
    """一个引擎在整份语料上的结果。"""

    engine: str
    recalled_cases: int = 0
    hit_cases: int = 0
    expected_total: int = 0
    expected_hit: int = 0
    forbidden_total: int = 0
    forbidden_hit: int = 0
    chinese_total: int = 0
    chinese_kept: int = 0
    seconds: float = 0.0
    per_case: list[dict[str, Any]] = field(default_factory=list)

    @property
    def case_hit_rate(self) -> float:
        """整条 case 全中的比例（严格口径）。"""
        return self.hit_cases / self.recalled_cases if self.recalled_cases else 0.0

    @property
    def term_hit_rate(self) -> float:
        """期望词命中率（宽松口径，逐词统计）。"""
        return self.expected_hit / self.expected_total if self.expected_total else 0.0

    @property
    def forbidden_rate(self) -> float:
        """误召回率：召回文本里出现了不该出现的词。"""
        return self.forbidden_hit / self.forbidden_total if self.forbidden_total else 0.0

    @property
    def chinese_kept_rate(self) -> float:
        """中文保留率：抽出的事实里含中文实体的比例。"""
        return self.chinese_kept / self.chinese_total if self.chinese_total else 0.0


def _user_texts(case: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for item in case.get("rounds") or []:
        if isinstance(item, dict):
            user = item.get("user")
            if isinstance(user, str) and user.strip():
                out.append(user)
    return out


def _score(texts: list[str], expected: list[str], forbidden: list[str]) -> tuple[int, int, int]:
    """返回 (命中期望词数, 期望词总数, 命中禁用词数)。"""
    blob = "\n".join(texts)
    hit = sum(1 for term in expected if term and term in blob)
    bad = sum(1 for term in forbidden if term and term in blob)
    return hit, len(expected), bad


def _chinese_kept(texts: list[str]) -> tuple[int, int]:
    """统计抽出的事实里有多少条含中文（用于中文保留率）。"""
    total = len(texts)
    kept = sum(1 for t in texts if CJK.search(t or ""))
    return kept, total


# --------------------------------------------------------------------------
# mem0 侧
# --------------------------------------------------------------------------


def run_mem0(
    cases: list[dict[str, Any]],
    backend: Any,
    prompt: str,
) -> EngineResult:
    result = EngineResult(engine="mem0")
    client = backend.memory_client
    for case in cases:
        if case.get("kind") != "recall":
            continue
        scope = f"cmp_{case['name']}"
        started = time.time()
        try:
            for payload in _user_texts(case):
                client.add(
                    [{"role": "user", "content": payload}],
                    user_id=scope,
                    agent_id="thinkback",
                    metadata={"memory_scope_id": scope},
                    infer=True,
                    prompt=prompt,
                )
            # mem0 的 ``search`` 不接受顶层 user_id/agent_id（只有 ``add`` 接受），
            # 作用域必须走 ``filters``。口径与 ``Mem0LibraryMemoryBackend._scope_kwargs``
            # 一致：同一份语料、同一批作用域，只是换个引擎。
            recalled = client.search(
                case["query"],
                filters={"user_id": scope, "agent_id": "thinkback"},
                top_k=TOP_K,
            )
            items = recalled.get("results") if isinstance(recalled, dict) else recalled
            texts = [
                str(item.get("memory") or item.get("text") or "")
                for item in items or []
                if isinstance(item, dict)
            ]
        except Exception as exc:  # noqa: BLE001 - 评测脚本，单条失败不中断
            result.per_case.append({"name": case["name"], "error": str(exc)[:300]})
            print(f"  ! mem0 失败 {case['name']}: {str(exc)[:160]}", file=sys.stderr)
            continue
        elapsed = time.time() - started
        result.seconds += elapsed
        expected = list(case.get("expected_terms") or [])
        forbidden = list(case.get("forbidden_terms") or [])
        hit, exp_total, bad = _score(texts, expected, forbidden)
        kept, kept_total = _chinese_kept(texts)
        result.recalled_cases += 1
        result.expected_total += exp_total
        result.expected_hit += hit
        result.forbidden_total += len(forbidden)
        result.forbidden_hit += bad
        result.chinese_total += kept_total
        result.chinese_kept += kept
        if exp_total and hit == exp_total:
            result.hit_cases += 1
        result.per_case.append(
            {
                "name": case["name"],
                "expected_hit": hit,
                "expected_total": exp_total,
                "forbidden_hit": bad,
                "recall_count": len(texts),
                "seconds": round(elapsed, 2),
            }
        )
    return result


# --------------------------------------------------------------------------
# Hindsight 侧
# --------------------------------------------------------------------------


def run_hindsight(
    cases: list[dict[str, Any]],
    client: Any,
) -> EngineResult:
    result = EngineResult(engine="hindsight")
    for case in cases:
        if case.get("kind") != "recall":
            continue
        bank = f"cmp_{case['name']}"
        started = time.time()
        try:
            for payload in _user_texts(case):
                client.retain(bank_id=bank, content=payload)
            response = client.recall(bank_id=bank, query=case["query"], max_tokens=4096)
            data = response.model_dump() if hasattr(response, "model_dump") else response
            items = data.get("results") or data.get("facts") or []
            texts = []
            for item in items:
                if isinstance(item, dict):
                    texts.append(str(item.get("text") or item.get("memory") or ""))
                else:
                    texts.append(str(item))
        except Exception as exc:  # noqa: BLE001
            result.per_case.append({"name": case["name"], "error": str(exc)[:300]})
            print(f"  ! Hindsight 失败 {case['name']}: {str(exc)[:160]}", file=sys.stderr)
            continue
        elapsed = time.time() - started
        result.seconds += elapsed
        expected = list(case.get("expected_terms") or [])
        forbidden = list(case.get("forbidden_terms") or [])
        hit, exp_total, bad = _score(texts, expected, forbidden)
        kept, kept_total = _chinese_kept(texts)
        result.recalled_cases += 1
        result.expected_total += exp_total
        result.expected_hit += hit
        result.forbidden_total += len(forbidden)
        result.forbidden_hit += bad
        result.chinese_total += kept_total
        result.chinese_kept += kept
        if exp_total and hit == exp_total:
            result.hit_cases += 1
        result.per_case.append(
            {
                "name": case["name"],
                "expected_hit": hit,
                "expected_total": exp_total,
                "forbidden_hit": bad,
                "recall_count": len(texts),
                "seconds": round(elapsed, 2),
            }
        )
    return result


def _report(result: EngineResult) -> str:
    return (
        f"[{result.engine}] 词命中率 {result.term_hit_rate:.3f}"
        f"（{result.expected_hit}/{result.expected_total}）"
        f"｜整条命中率 {result.case_hit_rate:.3f}"
        f"（{result.hit_cases}/{result.recalled_cases}）"
        f"｜误召回 {result.forbidden_rate:.3f}"
        f"｜中文保留 {result.chinese_kept_rate:.3f}"
        f"｜耗时 {result.seconds:.1f}s"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Hindsight vs mem0 中文语料对比评测")
    parser.add_argument("--cases", type=int, default=0, help="用前 N 条 recall 语料（0=全部）")
    parser.add_argument("--corpus", default="tests/eval/semiconductor_cases.json")
    parser.add_argument(
        "--report", default="docs/research/engine-comparison-hindsight-vs-mem0.json"
    )
    parser.add_argument(
        "--hindsight-url",
        default=os.getenv("THINKBACK_EVAL_HINDSIGHT_URL", "http://localhost:8888"),
    )
    parser.add_argument("--skip-hindsight", action="store_true", help="只跑 mem0")
    parser.add_argument("--skip-mem0", action="store_true", help="只跑 Hindsight")
    args = parser.parse_args()

    corpus_path = Path(args.corpus)
    if not corpus_path.exists():
        print(f"语料不存在：{corpus_path}", file=sys.stderr)
        return 2
    raw = json.loads(corpus_path.read_text(encoding="utf-8"))
    cases = raw["cases"] if isinstance(raw, dict) else raw
    recall_cases = [c for c in cases if c.get("kind") == "recall"]
    if args.cases:
        recall_cases = recall_cases[: args.cases]
    if not recall_cases:
        print("没有 recall 语料", file=sys.stderr)
        return 2
    print(
        f"语料：{len(recall_cases)} 条 recall case，"
        f"{sum(len(c.get('expected_terms') or []) for c in recall_cases)} 个期望词"
    )

    results: list[EngineResult] = []

    if not args.skip_mem0:
        from thinkback.api.dependencies import get_memory_backend  # noqa: PLC0415
        from thinkback.domain.prompts import (  # noqa: PLC0415
            DEFAULT_EXTRACTION_INSTRUCTIONS,
        )
        from thinkback.infra.config import get_settings  # noqa: PLC0415
        from thinkback.infra.milvus_collection import eval_settings  # noqa: PLC0415

        print("→ 跑 mem0 ...")
        # 集合指向评测集合（与 eval_prompt_ab / eval_extraction_mode_ab 同口径）：
        # 评测数据不写进生产集合，生产集合的「新旧行数一致」判据（ADR-0007）
        # 才对得上。
        settings = eval_settings(get_settings())
        backend = get_memory_backend(settings)
        prompt = build_extraction_prompt(DEFAULT_EXTRACTION_INSTRUCTIONS)
        mem0_result = run_mem0(recall_cases, backend, prompt)
        print(_report(mem0_result))
        results.append(mem0_result)

    if not args.skip_hindsight:
        from hindsight_client import Hindsight  # noqa: PLC0415

        print("→ 跑 Hindsight ...")
        hs_client = Hindsight(base_url=args.hindsight_url)
        hs_result = run_hindsight(recall_cases, hs_client)
        print(_report(hs_result))
        results.append(hs_result)

    by_engine = {r.engine: r for r in results}
    payload = {
        "corpus": str(corpus_path),
        "top_k": TOP_K,
        "case_count": len(recall_cases),
        "engines": {
            r.engine: {
                "term_hit_rate": round(r.term_hit_rate, 4),
                "case_hit_rate": round(r.case_hit_rate, 4),
                "forbidden_rate": round(r.forbidden_rate, 4),
                "chinese_kept_rate": round(r.chinese_kept_rate, 4),
                "expected_hit": r.expected_hit,
                "expected_total": r.expected_total,
                "hit_cases": r.hit_cases,
                "recalled_cases": r.recalled_cases,
                "seconds": round(r.seconds, 1),
                "per_case": r.per_case,
            }
            for r in results
        },
    }
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n报告已写入 {report_path}")

    if "mem0" not in by_engine or "hindsight" not in by_engine:
        print("只跑了一个引擎，无从比较")
        return 0
    mem0_r = by_engine["mem0"]
    hs_r = by_engine["hindsight"]
    print()
    print(f"mem0      词命中 {mem0_r.term_hit_rate:.3f}｜整条 {mem0_r.case_hit_rate:.3f}")
    print(f"Hindsight 词命中 {hs_r.term_hit_rate:.3f}｜整条 {hs_r.case_hit_rate:.3f}")

    if hs_r.term_hit_rate < RECALL_FLOOR:
        print(f"❌ Hindsight 词命中 {hs_r.term_hit_rate:.3f} 低于地板 {RECALL_FLOOR:.2f}")
        return 1
    if hs_r.term_hit_rate < mem0_r.term_hit_rate:
        print("❌ Hindsight 词命中低于 mem0，接入前需重新评估")
        return 1
    print("✅ Hindsight 不劣于 mem0")
    return 0


def build_extraction_prompt(instructions: str) -> str:
    """与 Thinkback 现网一致的抽取指令（ADR-0014 的服务侧拼接口径）。"""
    from thinkback.domain.prompts import build_extraction_prompt as _build  # noqa: PLC0415

    return _build(instructions)


if __name__ == "__main__":
    sys.exit(main())
