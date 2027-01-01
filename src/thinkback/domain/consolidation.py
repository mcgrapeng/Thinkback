"""L3 后台巩固（consolidation）：多条原子事实 → 一条更高层观察（执行规格 §4 c）。

**为什么是「后台」**：巩固要 LLM 调用 + 全量比较。放在写入路径里同步做，会
把写入延迟绑在 LLM 延迟上 —— 那是把可选的整理变成必需的写入。

**为什么判据是确定性的**：触发条件是「**同一类型 + 同一冲突键**的 ACTIVE
事实达到阈值」，不是「LLM 觉得这些像」。判据确定 ⇒ 同一份数据每次触发
同样的巩固，不会因为模型心情不同而反复重写。

**为什么观察也是普通 L3 记忆**：观察要能**被召回**（否则巩固没有价值）、
**被删除**（否则它成了不可治理的旁支）。它只是**多了一条构成关系**
（指向它由哪些原子事实组成）。

**明确不做**（追了会伤定位）：agentic 主动记忆写入、多模态、参数化记忆、
GPU 图谱引擎、知识图谱数据库。

对齐：Hindsight 的 ``engine/consolidation/``、MemOS 的 dreaming、
Letta 的 sleep-time —— 都是「多条原子事实 → 一条更高层观察」这一层。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

#: ``complete(system, user) -> text``：与 ``OpenAICompatibleLLMClient.complete``
#: 及自建抽取的注入形态一致。
LLMCompleter = Callable[[str, str], str]

#: 巩固的 system 角色说明。
_CONSOLIDATION_SYSTEM = (
    "You are a memory consolidation engine. Given several atomic facts about "
    "the same subject, write ONE higher-level observation that they all support. "
    "Return ONLY the observation text, with no preamble, no list, and no code fence."
)

#: 巩固的用户指令（拼在事实列表之前）。
_CONSOLIDATION_INSTRUCTIONS = """Additional requirements:
1. Output exactly ONE sentence, in the SAME language as the facts (Chinese facts → Chinese observation).
2. The observation MUST be supported by ALL the given facts. Do not add anything the facts do not say.
3. Do not repeat the facts verbatim — an observation is a higher-level statement, not a copy.
4. Never translate names, nicknames, places, or brands into English.
5. If the facts do not support any single observation, reply with exactly: NONE
"""

#: 触发巩固所需的最小事实条数。
#:
#: 2 条才能构成「合并」（1 条不是合并，是重复）。更高会让巩固太晚 ——
#: 事实攒到 5 条才总结，用户已经不需要早期那条了。
DEFAULT_MIN_FACTS = 3

#: 单次巩固最多合并多少条事实。
#:
#: 上限是为了**可读性**与**可溯源**：一条观察由 20 条事实组成时，
#: 「这条观察凭什么这么说」已经没法核对了。剩下的事实留到下一轮。
DEFAULT_MAX_FACTS = 8


@dataclass(frozen=True)
class ConsolidationGroup:
    """一组可巩固的原子事实。

    ``conflict_key`` 是分组依据（槽位名或属性名）—— 同一键的事实讲的是
    **同一件事**，合并它们才说得通。
    """

    conflict_key: str
    memory_type: str
    memory_ids: tuple[str, ...]
    memory_texts: tuple[str, ...]

    @property
    def size(self) -> int:
        return len(self.memory_ids)


def group_consolidation_candidates(
    entries: list[tuple[str, str, str, str]],
    *,
    min_facts: int = DEFAULT_MIN_FACTS,
    max_facts: int = DEFAULT_MAX_FACTS,
) -> list[ConsolidationGroup]:
    """把原子事实按「类型 + 冲突键」分组，挑出够数的组。

    参数：
      entries：``(memory_id, memory_type, conflict_key, memory_text)`` 四元组。
        **conflict_key 为空的条目不进任何组** —— 没有键的事实讲的是哪件事
        不确定，合并它们会产生胡话。
      min_facts：达到多少条才巩固。
      max_facts：单次最多合并多少条（超出的留给下一轮）。

    返回：可巩固的组（按条数从多到少 —— 先 consolidate 影响面大的）。
    """
    buckets: dict[tuple[str, str], list[tuple[str, str, str, str]]] = {}
    for entry in entries:
        memory_id, memory_type, conflict_key, memory_text = entry
        if not conflict_key:
            continue
        buckets.setdefault((memory_type, conflict_key), []).append(entry)

    groups: list[ConsolidationGroup] = []
    for (memory_type, conflict_key), bucket in buckets.items():
        if len(bucket) < min_facts:
            continue
        # 同一组内按 memory_id 排序 ⇒ 每次取到的是**同一批**（与写入顺序
        # 无关），巩固结果可复现。
        ordered = sorted(bucket, key=lambda item: item[0])[:max_facts]
        groups.append(
            ConsolidationGroup(
                conflict_key=conflict_key,
                memory_type=memory_type,
                memory_ids=tuple(item[0] for item in ordered),
                memory_texts=tuple(item[3] for item in ordered),
            )
        )
    groups.sort(key=lambda group: (-group.size, group.conflict_key))
    return groups


def consolidate_group(
    group: ConsolidationGroup,
    *,
    complete: LLMCompleter,
) -> str | None:
    """把一组原子事实写成一条观察。

    返回观察正文；模型说「这些事实不支持一个观察」时返回 ``None``（**不硬凑**
    —— 一条没有依据的观察比没有观察更糟）。

    **失败不上抛**：LLM 不可达时返回 ``None``，调用方跳过本轮。巩固是
    **可选的整理**，失败不该影响写入或召回。
    """
    if group.size < 2:
        return None
    facts = "\n".join(f"- {text}" for text in group.memory_texts)
    prompt = (
        f"{_CONSOLIDATION_INSTRUCTIONS}\n\n"
        f"## Atomic Facts (subject: {group.conflict_key})\n{facts}\n\n"
        "## Observation\n"
    )
    try:
        raw = complete(_CONSOLIDATION_SYSTEM, prompt)
    except Exception:  # noqa: BLE001 - 巩固失败不影响写入与召回
        return None
    observation = (raw or "").strip()
    # 模型可能带上 markdown 围栏或前言 —— 只取第一行正文。
    if observation.startswith("```"):
        lines = [line for line in observation.splitlines() if line.strip()]
        observation = lines[1].strip() if len(lines) > 2 else ""
    elif "\n" in observation:
        observation = observation.splitlines()[0].strip()
    if not observation or observation.upper() == "NONE":
        return None
    return observation
