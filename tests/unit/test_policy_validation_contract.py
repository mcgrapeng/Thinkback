"""配置策略的机器可读校验：``domain/policy_validation.conflict_policy_findings``。

与运行时告警共用同一判定：声明了 ``conflict='overwrite'`` 却没有 per-type
抽取指令的类型，覆盖策略只对固定 P0 槽位生效，对垂类事实是**空配置**。

「空配置」的实际后果：运维在 profile 里写了 ``conflict: overwrite``，
以为「同类事实新来的覆盖旧的」，而运行时根本没有为该类型抽取出任何
事实 —— 覆盖策略从未生效。没有告警时，这是**静默失效**。

所以这里要钉死的是**告警的判据边界**：

- 只有 ``overwrite`` 需要抽取指令 —— ``append`` / ``none`` 不需要；
- 只有**没有**抽取指令才告警 —— 有抽取指令的 overwrite 是正常配置；
- 告警内容要能定位到具体类型（运维按名字改配置）。
"""

from __future__ import annotations

from thinkback.domain.memory_types import MemoryTypeRegistry, MemoryTypeSpec
from thinkback.domain.policy_validation import conflict_policy_findings


def _spec(**overrides: object) -> MemoryTypeSpec:
    base: dict[str, object] = {"name": "custom"}
    base.update(overrides)
    return MemoryTypeSpec(**base)  # type: ignore[arg-type]


def _registry(*specs: MemoryTypeSpec) -> MemoryTypeRegistry:
    return MemoryTypeRegistry(types={spec.name: spec for spec in specs})


def test_an_overwrite_type_without_an_extraction_prompt_is_flagged() -> None:
    findings = conflict_policy_findings(_registry(_spec(name="medical", conflict="overwrite")))

    assert len(findings) == 1
    finding = findings[0]
    assert finding["type"] == "medical"
    assert finding["conflict"] == "overwrite"
    assert finding["code"] == "overwrite_without_extraction_prompt"
    assert finding["has_extraction_prompt"] is False


def test_an_overwrite_type_with_an_extraction_prompt_is_not_flagged() -> None:
    """有抽取指令的 overwrite 是正常配置 —— 不能误报。"""

    findings = conflict_policy_findings(
        _registry(
            _spec(
                name="medical",
                conflict="overwrite",
                extraction_prompt_text="抽取医疗类事实",
            )
        )
    )

    assert findings == []


def test_an_append_type_without_an_extraction_prompt_is_not_flagged() -> None:
    """append 不需要抽取指令 —— 只有 overwrite 的覆盖语义依赖它。"""

    findings = conflict_policy_findings(_registry(_spec(name="custom", conflict="append")))

    assert findings == []


def test_a_none_type_without_an_extraction_prompt_is_not_flagged() -> None:
    findings = conflict_policy_findings(_registry(_spec(name="custom", conflict="none")))

    assert findings == []


def test_only_the_offending_types_are_flagged() -> None:
    """干净的 overwrite 与有指令的 overwrite 都不该进告警面。"""

    findings = conflict_policy_findings(
        _registry(
            _spec(name="clean_overwrite", conflict="overwrite", extraction_prompt_text="x"),
            _spec(name="broken", conflict="overwrite"),
            _spec(name="append_only", conflict="append"),
        )
    )

    assert [finding["type"] for finding in findings] == ["broken"]


def test_an_empty_registry_has_no_findings() -> None:
    assert conflict_policy_findings(_registry()) == []


def test_the_warning_message_explains_the_consequence() -> None:
    """告警文案要说清「为什么这条配置没用」—— 运维按文案去改。"""

    findings = conflict_policy_findings(_registry(_spec(name="medical", conflict="overwrite")))

    message = findings[0]["message"]
    assert "overwrite" in message
    assert "extraction prompt" in message
