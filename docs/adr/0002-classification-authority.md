# 数据分类的判定权在服务端

**Status:** implemented
**验收测试:** `tests/unit/test_classification_contract.py`; `tests/unit/test_service_gap_batch6_privacy.py`


敏感级别由服务端依据类型策略与检测器判定，调用方只能提交更严格的一级，不能放宽。SENSITIVE 与 RESTRICTED 内容连 L1 原文账本都不写入。

理由：L1 一旦落库，副本、备份与日志归档都算已经泄露，事后再擦除无法证明合规。代价是这类轮次没有原文可回放，审计只能看到范围与数量。
