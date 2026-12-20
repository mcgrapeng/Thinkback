"""语言识别与内容判定分派（ADR-0018 §3 / §4）。

``LANGUAGE_CAPABILITY_MATRIX`` 声明了每种语言在抽取 / 分词 / 判定三条轴上的
支持状态；先前它是一张「没人消费的声明清单」（一致性评审 3.7）。本模块给
「判定支持」这一列接上真正的消费方：

- ``detect_language``：按书写脚本识别文本语言（假名 → 日语；汉字 → 简/繁
  中文；拉丁字母 → 英文）。
- ``judgment_language``：判定用语言 —— 优先用记忆记录上存的抽取语言标记，
  缺失时从文本识别。
- ``judgment_supported``：读矩阵的「判定支持」列。不支持的语言（当前的日语、
  以及识别不出的未知文本）**跳过**槽位级来源校验，而不是拿中文正则去判 ——
  那会产生大量误杀（ADR-0018 §3）。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from thinkback.domain.engine import Language, language_support

_KANA = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\uff66-\uff9f]")
_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LATIN = re.compile(r"[A-Za-z]")

# 只收「繁体字形与简体字形不同、且日常文本里常见」的字作启发式判据。
# 这不是完整的简繁对照表 —— 判定策略对简繁是同一套中文策略（ADR-0018 §3：
# 繁体复用中文策略），区分只为了把源字形如实记进语言标记。
_TRADITIONAL_ONLY = frozenset(
    "們這裡個來說時會對為與從國學開關門車馬東長風飛書寫讀買賣聽愛見覺話語讓給還進遠連運選擇區別萬億產業專"
    "關係機問題實現發動樣點無嗎"
)


def detect_language(text: str) -> Language | None:
    """按书写脚本识别文本语言；识别不出返回 ``None``。

    优先级：假名（日语）→ 汉字（简/繁中文）→ 拉丁字母（英文）。混合文本
    按「先命中」的脚本归类 —— 判定策略只需要一个语言标签，不做逐词分片。
    """

    if not text or not text.strip():
        return None
    if _KANA.search(text):
        return Language.JAPANESE
    if _HAN.search(text):
        if any(char in _TRADITIONAL_ONLY for char in text):
            return Language.TRADITIONAL_CHINESE
        return Language.SIMPLIFIED_CHINESE
    if _LATIN.search(text):
        return Language.ENGLISH
    return None


def judgment_language(text: str, metadata: Mapping[str, Any] | None = None) -> Language | None:
    """判定用语言：优先读记忆记录上的语言标记，缺失时从文本识别。"""

    if metadata:
        raw = metadata.get("language")
        if isinstance(raw, str) and raw.strip():
            try:
                return Language(raw.strip())
            except ValueError:
                pass
    return detect_language(text)


def judgment_supported(language: Language | None) -> bool:
    """该语言是否支持槽位/来源级内容判定（读 ``LANGUAGE_CAPABILITY_MATRIX``）。

    未知语言（``None``）视为不支持：拿中文规则去判一条认不出语言的记忆，
    正是 ADR-0018 要避免的误杀来源。
    """

    if language is None:
        return False
    return language_support(language)[2]
