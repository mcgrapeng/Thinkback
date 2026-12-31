"""实体-事实边的抽取（B7(a) / ADR-0042）。

**边从哪来**：per-type 抽取指令已经保证 ``属性名：值`` 格式
（``extract_attribute_name`` 已在用，冲突键就靠它）。所以边的来源是
**属性名** —— 零新增抽取成本。

**为什么不做自由文本实体解析**：那需要中文实体消歧（「张工」是同一个人吗？
「3nm」是节点还是产品型号？），是另一个量级的工程，且**没有客观判据**
（没有标准答案可对）。属性名口径是抽取指令的一部分 —— 可读、可审计、可改。

**边的种类**：目前只有 ``attribute``（属性边）。留 ``entity_kind`` 字段是为了
以后加别的种类时不用改表结构 —— 但**现在**不预判别的种类。

**纯函数**：这个模块不碰数据库、不碰引擎，只做「文本 → 实体名」的判定。
可测性优先：它是 B7(a) 唯一的判定入口。
"""

from __future__ import annotations

from thinkback.domain.memory_types import extract_attribute_name

#: 实体边的种类：属性边（事实讲某个属性）。
ENTITY_KIND_ATTRIBUTE = "attribute"


def extract_entity_names(
    memory_text: str,
    *,
    uses_attribute_keys: bool = True,
) -> tuple[str, ...]:
    """这条事实讲的实体名（当前只有属性名）。

    参数：
      memory_text：事实正文。
      uses_attribute_keys：该类型是否用属性名做冲突键（profile 里的
        ``conflict: overwrite`` 声明）。**不用属性名做冲突键的类型不落属性边**
        —— 它的属性名不是该类型的语义边界，给它落边会让图上出现
        「这个类型也有这个属性」的错觉。

    返回：实体名元组（当前最多一个；用元组是为了以后多实体时不用改签名）。
    """
    if not uses_attribute_keys:
        return ()
    name = extract_attribute_name(memory_text)
    if not name:
        return ()
    return (name,)
