"""抽取模式 A/B：同一语料、同一指令，只换「谁来抽取」。

为什么需要它：自建抽取（``extraction_mode="own"``）已接线但默认关闭 —— 抽取
指令是实测调优出来的（8 条约束，消融实验证明每条承重，精简版空抽率 1.00），
自建抽取的**等价性**还没在真实语料上验证过。切默认之前必须量一次：

- 覆盖率（期望事实抽到了多少）—— 低于 mem0 就说明自建丢了东西
- 空抽率（该抽却没抽的轮次占比）—— 高了就是静默丢事实
- 中文合规率（实体是否逐字保留）—— 指令第 1/3 条明写不许翻译
- 单轮耗时 —— 自建多一次 LLM 往返，延迟要可接受

与 ``eval_prompt_ab.py`` 的区别：那个比**指令变体**（同一引擎换 prompt），
这个比**抽取权归属**（同一指令换执行者）。两者不能互相替代。

跑法（需要可达的 LLM / embedding endpoint 与 Milvus）::

    MILVUS_URL=http://localhost:19531 \
    DATABASE_URL=postgres://postgres:pwd@localhost:5434/thinkback \
    .venv/bin/python tests/script/eval_extraction_mode_ab.py

退出码 0 = 自建抽取不劣于引擎（覆盖率不低于地板且不比 mem0 低）；
非 0 = 自建抽取有回归，不要切默认。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from dotenv import load_dotenv

# 代理清理必须在模块级调用之前就 import 好：``_prepare_environment()`` 在
# 模块级被调用，而函数体里的名字在调用那一刻就要求已绑定。
from thinkback.infra.net_env import disable_env_proxy

CJK = re.compile(r"[一-鿿]")
# 覆盖率地板与 eval_prompt_ab 一致：低于它就是「抽不出东西」。
COVERAGE_FLOOR = 0.66


def _prepare_environment() -> None:
    argv = sys.argv[1:]
    env_file = None
    if "--env-file" in argv:
        index = argv.index("--env-file")
        env_file = argv[index + 1] if index + 1 < len(argv) else None
        if not env_file:
            raise SystemExit("--env-file 需要一个路径")
    load_dotenv(env_file)
    disable_env_proxy()


_prepare_environment()

from thinkback.api.dependencies import get_memory_backend  # noqa: E402
from thinkback.domain.prompts import DEFAULT_EXTRACTION_INSTRUCTIONS  # noqa: E402
from thinkback.infra.config import get_settings  # noqa: E402
from thinkback.infra.llm import OpenAICompatibleLLMClient  # noqa: E402
from thinkback.infra.milvus_collection import eval_settings  # noqa: E402
from thinkback.memory.own_extraction import extract_with_own_llm  # noqa: E402


@dataclass
class ModeResult:
    """一种抽取模式的评测结果。"""

    mode: str
    covered: int = 0
    expected: int = 0
    rounds: int = 0
    empty_rounds: int = 0
    chinese_hits: int = 0
    total_hits: int = 0
    seconds: float = 0.0
    per_case: list[dict[str, Any]] = field(default_factory=list)

    @property
    def coverage(self) -> float:
        return self.covered / self.expected if self.expected else 0.0

    @property
    def empty_rate(self) -> float:
        return self.empty_rounds / self.rounds if self.rounds else 0.0

    @property
    def chinese_rate(self) -> float:
        return self.chinese_hits / self.total_hits if self.total_hits else 0.0


def _user_rounds(case: dict[str, Any]) -> list[str]:
    rounds = case.get("rounds") or []
    texts: list[str] = []
    for item in rounds:
        if isinstance(item, dict):
            user = item.get("user")
            if isinstance(user, str) and user.strip():
                texts.append(user)
    return texts


def _mem0_texts(client: Any, payload: str, user_id: str, prompt: str) -> list[str]:
    """引擎抽取（``infer=True``）：现网行为。

    用 ``backend.memory_client``（mem0 原生）而不是 Thinkback 的封装 —— 与
    ``eval_prompt_ab`` 同口径，测的就是引擎自己的抽取能力。
    """

    outcome = client.add(
        [{"role": "user", "content": payload}],
        user_id=user_id,
        agent_id="thinkback",
        metadata={"memory_scope_id": "thinkback"},
        infer=True,
        prompt=prompt,
    )
    items = outcome.get("results") if isinstance(outcome, dict) else outcome
    return [
        str(item.get("memory") or item.get("text") or "")
        for item in items or []
        if isinstance(item, dict)
    ]


def _own_texts(completer: Any, payload: str) -> list[str]:
    """自建抽取：Thinkback 调 LLM，宽容解析。"""

    result = extract_with_own_llm(
        [{"role": "user", "content": payload}],
        instructions=DEFAULT_EXTRACTION_INSTRUCTIONS,
        complete=completer,
    )
    return list(result.candidates)


def run_mode(
    mode: str,
    cases: list[dict[str, Any]],
    *,
    client: Any,
    completer: Any,
) -> ModeResult:
    result = ModeResult(mode=mode)
    started = time.monotonic()
    for case in cases:
        expected = [str(term) for term in (case.get("expected_terms") or [])]
        texts: list[str] = []
        # 同一则语料的多个轮次共用一个作用域：引擎会拿已有记忆做关联，
        # 拆开就测不到「一条消息里含几件事实」这种真实情形。
        user_id = f"ab-{mode}-{uuid4().hex[:10]}"
        for payload in _user_rounds(case):
            if mode == "mem0":
                round_texts = _mem0_texts(client, payload, user_id, DEFAULT_EXTRACTION_INSTRUCTIONS)
            else:
                round_texts = _own_texts(completer, payload)
            texts.extend(round_texts)
            result.rounds += 1
            # 空抽按「这一轮有没有抽出东西」算，不是按累计。
            if not round_texts:
                result.empty_rounds += 1
        hits = [term for term in expected if any(term in text for text in texts)]
        result.covered += len(hits)
        result.expected += len(expected)
        result.total_hits += len(texts)
        result.chinese_hits += sum(1 for text in texts if CJK.search(text))
        result.per_case.append(
            {
                "case": case.get("name"),
                "hit": hits,
                "missed": [term for term in expected if term not in hits],
                "memories": len(texts),
            }
        )
    result.seconds = round(time.monotonic() - started, 1)
    return result


def _report(result: ModeResult) -> str:
    return (
        f"[{result.mode}] 覆盖率 {result.coverage:.2f}"
        f"（{result.covered}/{result.expected}）"
        f"｜空抽率 {result.empty_rate:.2f}"
        f"｜中文合规 {result.chinese_rate:.2f}"
        f"｜{result.seconds}s"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=int, default=8, help="用前 N 条语料")
    parser.add_argument("--corpus", default="tests/eval/semiconductor_cases.json")
    parser.add_argument("--env-file", default=None)
    parser.add_argument("--report", default=None, help="把结果写到这个 JSON 路径")
    args = parser.parse_args()

    corpus_path = Path(args.corpus)
    if not corpus_path.exists():
        print(f"语料不存在：{corpus_path}", file=sys.stderr)
        return 2
    corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
    # 语料是 ``{"cases": [...]}``（与 eval_prompt_ab 同源），不是裸数组。
    raw_cases = corpus["cases"] if isinstance(corpus, dict) else corpus
    cases = list(raw_cases)[: args.cases]
    if not cases:
        print("语料为空", file=sys.stderr)
        return 2

    # 集合必须指向评测集合：评测数据落进生产集合会污染 ADR-0007 的「新旧行数
    # 一致」回滚判据（与 eval_prompt_ab.py 同口径）。
    settings = eval_settings(get_settings())
    backend = get_memory_backend(settings)
    # mem0 原生客户端：与 eval_prompt_ab 同口径，测的就是引擎自己的抽取能力。
    client = backend.memory_client
    completer = OpenAICompatibleLLMClient(
        base_url=settings.memory_llm_base_url,
        api_key=settings.llm_api_key or "not-required",
        model=settings.memory_llm_model,
        timeout_seconds=60.0,
        max_tokens=2048,
    ).complete

    results = [
        run_mode(mode, cases, client=client, completer=completer) for mode in ("mem0", "own")
    ]

    for result in results:
        print(_report(result))

    by_mode = {result.mode: result for result in results}
    mem0_result = by_mode["mem0"]
    own_result = by_mode["own"]

    # 判据：自建抽取必须**不劣于**引擎 —— 覆盖率不低于地板，且不比 mem0 低。
    # 低于 mem0 就说明自建丢了东西（指令等价 ≠ 执行等价）。
    own_ok = own_result.coverage >= COVERAGE_FLOOR and own_result.coverage >= mem0_result.coverage
    print()
    print(
        f"地板 {COVERAGE_FLOOR:.2f}｜mem0 {mem0_result.coverage:.2f}｜own {own_result.coverage:.2f}"
    )
    print("结论：自建抽取不劣于引擎，可以切默认" if own_ok else "结论：自建抽取有回归，不要切默认")

    if args.report:
        Path(args.report).write_text(
            json.dumps(
                {
                    "report_type": "extraction_mode_ab",
                    "coverage_floor": COVERAGE_FLOOR,
                    "cases": len(cases),
                    "own_is_not_worse": own_ok,
                    "results": [
                        {
                            "mode": item.mode,
                            "coverage": item.coverage,
                            "covered": item.covered,
                            "expected": item.expected,
                            "empty_rate": item.empty_rate,
                            "chinese_rate": item.chinese_rate,
                            "seconds": item.seconds,
                            "per_case": item.per_case,
                        }
                        for item in results
                    ],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    return 0 if own_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
