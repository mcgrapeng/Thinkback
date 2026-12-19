"""配置策略的机器可读校验结果。

与运行时告警共用同一判定：声明了 ``conflict='overwrite'`` 却没有 per-type
抽取指令的类型，覆盖策略只对固定 P0 槽位生效，对垂类事实是空配置。
"""

from __future__ import annotations

from typing import Any

from thinkback.domain.memory_types import MemoryTypeRegistry


def conflict_policy_findings(registry: MemoryTypeRegistry) -> list[dict[str, Any]]:
    """返回声明了 overwrite 却算不出冲突键的机器可读告警。"""

    findings: list[dict[str, Any]] = []
    for spec in registry.types.values():
        if str(spec.conflict) != "overwrite" or spec.extraction_prompt_text:
            continue
        findings.append(
            {
                "type": spec.name,
                "conflict": "overwrite",
                "code": "overwrite_without_extraction_prompt",
                "message": (
                    "conflict='overwrite' has no per-type extraction prompt; "
                    "the overwrite policy only applies to facts matching fixed P0 slots"
                ),
                "has_extraction_prompt": False,
            }
        )
    return findings
