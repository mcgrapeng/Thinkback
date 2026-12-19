# 上下文视图是分段结构化的，不是自由文本

**Status:** implemented
**验收测试:** `tests/unit/test_l2_refresh_decisions_contract.py`; `tests/unit/test_recall_policy.py`; `tests/unit/test_l2_llm_summary.py`

L2 输出一组有名字的段（画像、近期事实、未决事项、约束），可以附带自由文本，但段是主结构。

理由：召回装配要按段选择、按预算裁剪，自由文本切不出段，只能整块取舍。分段是给装配用的，不是给读者看的叙述。

降级版（LLM 不可用时）按同样的段形状拼接原文，保证下游不需要为"有没有分段"写两套逻辑。
