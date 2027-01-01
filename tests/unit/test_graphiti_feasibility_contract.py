"""Graphiti 可行性验证的契约（B8 / ADR-0045）。

这条测试钉的不是「Graphiti 好不好」—— 那是外部事实，会随版本变化。
它钉的是**我们已经做过的判断没有被悄悄回退**：

1. spec §15 里那句「明确不做：接入第三个引擎」**已撤回**（换成「按端口契约
   逐项验证」）—— 不能偷偷加回来，否则「不接 Graphiti」和「不接第三个引擎」
   又混成一回事；
2. ADR-0015 的否决理由里**不再把已过期的 `group_id` 论据当成现行理由**
   （#2254 已关闭），而是指向 ADR-0045 的修订理由；
3. ADR-0045 明确结论为「不接为适配器」。
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SPEC = REPO_ROOT / "docs" / "specs" / "2026-10-26-thinkback-memory-plugin-design.md"
ADR_0015 = REPO_ROOT / "docs" / "adr" / "0015-engine-silent-failure-and-attribution.md"
ADR_0045 = REPO_ROOT / "docs" / "adr" / "0045-graphiti-feasibility-verification.md"


def _text(path: Path) -> str:
    assert path.exists(), f"文件不存在：{path}"
    return path.read_text(encoding="utf-8")


def test_the_third_engine_rejection_is_marked_withdrawn_in_the_spec() -> None:
    """spec §15 的「接入第三个引擎」必须标成撤回（~~删除线~~ + 指向 ADR-0045）。"""
    spec = _text(SPEC)

    assert "~~接入第三个引擎~~" in spec
    assert "已撤回，ADR-0045" in spec


def test_the_spec_now_judges_third_party_engines_by_the_port_contract() -> None:
    """撤回之后给的是新口径：按端口契约逐项验证，不按数量一刀切。"""
    spec = _text(SPEC)

    assert "端口契约逐项验证" in spec


def test_adr_0015_points_at_the_revised_rationale() -> None:
    """ADR-0015 的否决理由指向修订版，不再把 group_id 当成现行理由。"""
    adr = _text(ADR_0015)

    assert "ADR-0045" in adr
    assert "#2254 于 2026-12-08 关闭" in adr


def test_adr_0045_concludes_not_to_adopt_graphiti() -> None:
    """ADR-0045 的结论明确：不接 Graphiti 为适配器。"""
    adr = _text(ADR_0045)

    assert "**不接 Graphiti 为适配器**" in adr
    assert "只借鉴图算法" in adr
