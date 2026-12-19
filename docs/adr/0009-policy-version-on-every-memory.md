# 每条记忆记录产生它的策略版本

**Status:** implemented
**验收测试:** `tests/unit/test_memory_type_policy.py`; `tests/unit/test_service_gap_batch6_privacy.py`


记忆记录里带抽取器版本、嵌入器版本与策略版本，策略变更后仍能解释每条记忆是按哪版规则产生的。

理由：类型注册表与抽取 prompt 都会变，引擎也会升级。没有版本就无法解释一条记忆为什么长这样，也无法判断策略变更后哪些记忆需要重建。

代价：每条记录多几个字段，策略版本变更时要决定是否重放历史记忆。
