"""实体-事实边的抽取（B7(a) / ADR-0042）。

判据：
- ``属性名：值`` 格式 ⇒ 落一条属性边；
- 自由句 ⇒ 不落边（属性名不是它的语义边界）；
- 不用属性名做冲突键的类型 ⇒ 不落边（它的属性名不代表类型边界）。
"""

from __future__ import annotations

from thinkback.domain.entity_edges import (
    ENTITY_KIND_ATTRIBUTE,
    extract_entity_names,
)


def test_attribute_format_yields_one_entity_name() -> None:
    """``属性名：值`` ⇒ 一个实体名。"""
    assert extract_entity_names("工艺节点：3nm") == ("工艺节点",)


def test_free_sentence_yields_no_entity() -> None:
    """自由句没有属性名 ⇒ 不落边。

    为什么重要：自由句硬凑一个「实体名」会得到垃圾边（「用户负责」这种），
    而垃圾边比没边更糟 —— 图上会出现看起来有关系、实际没有的关系。
    """
    assert extract_entity_names("用户负责 28nm 工艺量产导入") == ()


def test_empty_value_is_not_an_entity() -> None:
    """``属性名：``（值为空）⇒ 不落边。

    冲突键那边同样不算（``extract_attribute_name`` 要求冒号后非空）——
    两边口径必须一致，否则会出现「有属性名但没有冲突键」的怪状态。
    """
    assert extract_entity_names("工艺节点：") == ()


def test_types_without_attribute_keys_get_no_edges() -> None:
    """不用属性名做冲突键的类型 ⇒ 不落边。

    它的属性名不是该类型的语义边界，落边会让图上出现「这个类型也有这个
    属性」的错觉 —— 比没有边更误导。
    """
    assert extract_entity_names("工艺节点：3nm", uses_attribute_keys=False) == ()


def test_the_entity_kind_is_the_attribute_kind() -> None:
    """当前只有属性边一种 —— 种类名是稳定的常量，不是随手写的字符串。"""
    assert ENTITY_KIND_ATTRIBUTE == "attribute"


def test_half_width_colon_is_accepted() -> None:
    """半角冒号也是属性名格式（抽取指令两种都可能出现）。"""
    assert extract_entity_names("机台: ASML-2000") == ("机台",)
