"""自建事实抽取的输出解析（纯函数，无 IO）。

为什么需要它：Thinkback 的抽取指令（``domain/prompts.py`` + ``profiles/prompts/
<ns>/<type>.vN.md``）是**实测调优出来的**（8 条全局约束，消融实验证明每条承重；
精简版空抽率 1.00）。所以自建抽取**不能重写指令**，只能复用它 —— 而复用它的
前提是能在 Thinkback 侧解析它的输出。

指令要求的输出形状（``domain/prompts.py`` 第 2 条）::

    {"memory": [{"id": "<sequential string>", "text": "<one self-contained memory>"}]}

形状本身极简，但模型输出**不可靠**（lumen 的实战教训）：全角引号、代码块包裹、
换键名（``results``）、截断、个别候选缺字段。任何一处不宽容都会**静默丢掉整轮
抽取** —— 表现为「一条都没抽到」，看起来像召回坏了而不是抽取坏了。

三条宽容原则（每条都对应一类实测失败）：

1. **逐条判定**：一条候选不合格只丢那一条。整批判定会让「模型漏一个字段」变成
   「这一轮全部作废」。
2. **形状救回**：直引号解析失败时，用「全角→半角引号」归一化再试一次（中文端点
   常见 ``{“memory”:[…]}``）。原文解析成功时不走归一化，值内合法的全角引号不受影响。
3. **键名兜底**：不认 ``memory`` 时退到 ``results`` / 首个数组值（模型偶发换键名）。

被丢弃的候选必须**计数**（``dropped``）—— 「模型给了但我们没吃下」要可观测、
可触发重试，不能静默归零。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

# 单轮抽取的候选上限。超出的计入 ``dropped``：模型多吐的候选每条都要一次嵌入
# + 一次写入，不能照单全收；但丢弃必须可观测。
MAX_CANDIDATES = 20

# 代码块包裹（```json ... ```）：模型常把 JSON 包在 markdown 里。
_FENCED = re.compile(r"```(?:json)?\s*([\s\S]*?)```")

# 全角引号 → 半角。**只在原文解析失败时**才用：值内合法的全角引号不该被改。
_FULLWIDTH_QUOTES = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'"})


@dataclass(frozen=True)
class ExtractedCandidate:
    """一条候选事实。``text`` 是自足的一条事实（指令要求「脱离原句也能读懂」）。"""

    text: str
    index: str = ""


@dataclass(frozen=True)
class ExtractionOutput:
    """解析结果。

    ``dropped`` 是被丢弃的候选数（判废 + 超上限 + 形状救不回）。它 > 0 说明
    「模型给了但我们没吃下」—— 调用方据此重试或告警，不能静默归零。

    ``payload_parsed`` 表示是否至少抠出了一个 JSON 对象（false = 连载荷都没
    抠出来，典型是截断）。
    """

    candidates: tuple[ExtractedCandidate, ...] = field(default_factory=tuple)
    dropped: int = 0
    payload_parsed: bool = False


def _iter_payloads(raw: str) -> list[tuple[object, bool]]:
    """从模型输出里抠出 JSON 对象。

    返回 ``[(payload, parsed), ...]``：``parsed=False`` 表示这个切片两种形态都
    解析失败（计一条判废），但**继续试下一个切片** —— 代码块与全文是两个来源。
    """

    text = raw.strip()
    sources = [match.group(1) for match in _FENCED.finditer(text)]
    sources.append(text)
    results: list[tuple[object, bool]] = []
    for source in sources:
        start = source.find("{")
        end = source.rfind("}")
        if start < 0 or end <= start:
            continue
        slice_text = source[start : end + 1]
        try:
            results.append((json.loads(slice_text), True))
        except (json.JSONDecodeError, ValueError):
            try:
                results.append((json.loads(slice_text.translate(_FULLWIDTH_QUOTES)), True))
            except (json.JSONDecodeError, ValueError):
                results.append((None, False))
    return results


def _candidate_list(payload: object) -> list[object] | None:
    """从载荷里取候选数组。

    键名兜底：``memory`` → ``results`` → 首个数组值。模型偶发换键名，换键名不该
    让整轮抽取归零。
    """

    if not isinstance(payload, dict):
        return None
    for key in ("memory", "memories", "results"):
        value = payload.get(key)
        if isinstance(value, list):
            return value
    for value in payload.values():
        if isinstance(value, list):
            return value
    return None


def _parse_one(item: object) -> ExtractedCandidate | None:
    """逐条判定：不合格返回 ``None``（只丢这一条，不牵连其余）。

    ``text`` 必须是**非空字符串**。指令第 2 条明写「Every "text" MUST be a plain
    string; never nest arrays or objects inside it」—— 但模型仍会偶发嵌套，所以
    这里只接受字符串，其余一律判废。
    """

    if not isinstance(item, dict):
        return None
    text = item.get("text")
    if not isinstance(text, str):
        return None
    stripped = text.strip()
    if not stripped:
        return None
    index = item.get("id")
    return ExtractedCandidate(text=stripped, index=str(index) if index is not None else "")


def parse_extraction_output(raw: str) -> ExtractionOutput:
    """宽容解析模型输出。

    逐条判定 + 形状救回 + 键名兜底；被丢弃的候选计入 ``dropped``。
    """

    if not isinstance(raw, str) or not raw.strip():
        return ExtractionOutput(candidates=(), dropped=0, payload_parsed=False)

    for payload, parsed in _iter_payloads(raw):
        if not parsed:
            # 这个切片两种形态都救不回（截断 / 畸形）⇒ 计一条判废，继续试下一个切片。
            continue
        items = _candidate_list(payload)
        if items is None:
            # JSON 语法过了但形状不对（外层不是对象 / 找不到数组）。
            continue
        candidates: list[ExtractedCandidate] = []
        dropped = 0
        for item in items:
            candidate = _parse_one(item)
            if candidate is None:
                dropped += 1
                continue
            if len(candidates) >= MAX_CANDIDATES:
                # 超上限：计一条判废（模型给了但我们没吃下）。
                dropped += 1
                continue
            candidates.append(candidate)
        if candidates:
            return ExtractionOutput(
                candidates=tuple(candidates),
                dropped=dropped,
                payload_parsed=True,
            )
        # 数组里一条都没留下：仍要留下判废计数（否则「模型给了但没吃下」不可观测）。
        # 至少 1：形状对但全部判废时，逐条计数可能为 0（空数组），此时仍算一次
        # 「有载荷但零产出」，调用方要能看见。
        return ExtractionOutput(
            candidates=(),
            dropped=max(dropped, 1),
            payload_parsed=True,
        )

    # 所有切片都抠不出可用载荷：计一条判废（截断 / 纯文本回复）。
    return ExtractionOutput(candidates=(), dropped=1, payload_parsed=False)
