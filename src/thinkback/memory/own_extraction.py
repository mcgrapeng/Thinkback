"""自建事实抽取器：调 LLM + 宽容解析（无 mem0 依赖）。

为什么自建：mem0 的 ``infer=True`` 把抽取放在**它自己的进程内**做，Thinkback
看不到中间结果 —— 既无法在抽取后做归属校验（``domain/attribution.py``），
也无法在 LLM 故障时给出精确的 degraded 原因。``infer=False`` 时 mem0 退化为
纯向量存储（每条 message 原样存一条记忆并返回 ADD 事件），抽取权就回到了
Thinkback 手里。

**指令不重写**：``domain/prompts.py`` 的 8 条全局约束是实测调优出来的（消融
实验证明每条承重，精简版空抽率 1.00）。这里只负责**组装 + 调用 + 解析**，
指令正文仍由 ``build_extraction_prompt`` 与类型注册表提供。

为什么是「可注入的 callable」而不是具体类：service 层已经用同样的形态注入
L2 合成器（``l2_summary_composer``）。保持一致，且测试里不需要真 LLM。

抽取失败（LLM 不可达 / 输出全废）**必须抛错**，由调用方把任务标 FAILED +
``degradation_reasons`` —— 与既有 L3 写失败同口径。**不能静默降级成
``infer=False``**：那会把「没抽出来」伪装成「原样存了一条」，是新的静默失败。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from loguru import logger

from thinkback.domain.extraction import ExtractionOutput, parse_extraction_output

# ``complete(system, user) -> text``：与 ``OpenAICompatibleLLMClient.complete``
# 及 L2 合成器的注入形态一致。
LLMCompleter = Callable[[str, str], str]

# 抽取的 system 角色说明。指令正文（全局 + 类型）作为 user 消息传入 ——
# 与 mem0 的做法一致（它把 custom_instructions 拼进 user prompt）。
_EXTRACTION_SYSTEM = (
    "You are a memory extraction engine. Follow the instructions exactly and "
    "return ONLY the requested JSON object, with no prose and no code fence."
)


@dataclass(frozen=True)
class OwnExtractionResult:
    """一次自建抽取的结果。

    ``dropped`` > 0 表示「模型给了但我们没吃下」—— 调用方据此告警或重试。
    """

    candidates: tuple[str, ...]
    dropped: int
    payload_parsed: bool


class OwnExtractionError(RuntimeError):
    """自建抽取失败：LLM 不可达，或输出完全不可用。

    继承 ``RuntimeError`` 保持 HTTP/gRPC 的消息子串映射兼容。
    """

    def __init__(self, reason: str, *, dropped: int = 0, payload_parsed: bool = False) -> None:
        self.reason = reason
        self.dropped = dropped
        self.payload_parsed = payload_parsed
        super().__init__(f"own extraction failed: {reason}")


def build_transcript(messages: list[dict[str, Any]]) -> str:
    """把一轮消息拼成抽取输入。

    角色标签用 ``role:`` 前缀 —— 指令要求模型「从 whichever message is present
    抽取」，标签让它知道谁说的。空内容跳过（否则会抽出「user: 」这种空事实）。
    """

    lines: list[str] = []
    for message in messages:
        role = str(message.get("role", "") or "").strip()
        content = str(message.get("content", "") or "").strip()
        if not role or not content:
            continue
        lines.append(f"{role}: {content}")
    return "\n".join(lines)


def extract_with_own_llm(
    messages: list[dict[str, Any]],
    *,
    instructions: str,
    complete: LLMCompleter,
    min_candidates: int = 0,
) -> OwnExtractionResult:
    """调 LLM 抽取事实并解析。

    参数：
      messages: 已按 ``source_roles`` 过滤的受信消息（**不含** assistant）
      instructions: ``build_extraction_prompt`` 拼好的「全局 + 类型」指令
      complete: LLM 调用入口
      min_candidates: 期望至少抽到几条。0 表示「抽不到也算成功」（寒暄本来就
        抽不出事实）。> 0 时少于它视为失败 —— 用于「这条消息明明有事实」的
        场景（指令第 7 条：含事实却返回空列表是 WRONG）。

    失败口径：
      - LLM 抛错 ⇒ 包装成 :class:`OwnExtractionError` 上抛（不吞）
      - 输出零候选且 ``min_candidates > 0`` ⇒ 上抛（模型该抽却没抽）
      - 输出零候选且 ``min_candidates == 0`` ⇒ 正常返回（寒暄）

    绝不静默降级成 ``infer=False``：那会把「没抽出来」伪装成「原样存了一条」。
    """

    transcript = build_transcript(messages)
    if not transcript:
        # 没有可抽取的内容（全部是空消息）：不是失败，是「本轮无事实」。
        return OwnExtractionResult(candidates=(), dropped=0, payload_parsed=False)

    log = logger.bind(transcript_length=len(transcript), instructions_length=len(instructions))
    log.debug("own extraction started")
    try:
        raw = complete(_EXTRACTION_SYSTEM, f"{instructions}\n\n## New Messages\n{transcript}")
    except Exception as exc:  # noqa: BLE001 - LLM 故障必须上抛，不得降级
        log.bind(error_type=type(exc).__name__).warning("own extraction llm call failed")
        raise OwnExtractionError(f"llm call failed: {type(exc).__name__}") from exc

    parsed: ExtractionOutput = parse_extraction_output(raw)
    texts = tuple(candidate.text for candidate in parsed.candidates)
    log.bind(
        candidate_count=len(texts),
        dropped=parsed.dropped,
        payload_parsed=parsed.payload_parsed,
    ).info("own extraction completed")

    if not texts and min_candidates > 0:
        raise OwnExtractionError(
            "no candidates extracted but the turn carries facts",
            dropped=parsed.dropped,
            payload_parsed=parsed.payload_parsed,
        )
    return OwnExtractionResult(
        candidates=texts,
        dropped=parsed.dropped,
        payload_parsed=parsed.payload_parsed,
    )
