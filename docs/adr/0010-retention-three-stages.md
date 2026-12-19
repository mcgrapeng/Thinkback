# 保留期分三段执行

**Status:** implemented
**验收测试:** `tests/unit/test_retention_contract.py`; `tests/unit/test_memory_retention.py`; `tests/unit/test_retention_three_stages_e2e.py`


到期的事实先不可达（mem0 的 expiration 隐藏 + 本地到期过滤 + decay 抑制），经过 7 天宽限期后，由独立的保留期作业做物理清理。

理由：到期立即物理删除会让"用户改口"这类场景无法挽回，宽限期太长则存储无界。抑制与删除在审计上必须能区分，所以两段之间留出可恢复的窗口。物理清理覆盖治理行、向量与引擎侧历史；审计只留计数与操作元数据，不删；备份与日志归档不在这个作业范围内，对外声明由运维策略负责。

代价：保留期内存储不下降；作业本身要按 namespace 配置并默认关闭。

**补充（ADR-0028）**：decay 不得抑制已到期的行。保留期作业只查 ACTIVE 行，
decay 一旦把已到期的记忆置成 SUPPRESSED，它就永远不在作业的视野里 ——
数据无限期留存。已到期记忆的归宿是保留期作业，不是 decay。
