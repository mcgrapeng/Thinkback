# 一次 append 收一条事件，幂等锚点就是事件 ID

**Status:** implemented
**验收测试:** `tests/unit/test_memory_contracts.py`; `tests/unit/test_mcp_idempotency_contract.py`; `tests/unit/test_integration_contract.py`


写入接口一次接收一条原始事件，调用方提供的全局唯一事件 ID 同时充当幂等锚点，不引入独立的批次 ID。

理由：角色必须放开到 user、assistant、tool、system，工具结果与单向事实才是企业助手的实际形态；一条事件一个锚点让幂等语义没有歧义。批量写入用同一批次多次 append 实现，比引入两级标识少一套映射。约束（全局唯一）写进公开 schema 与 SDK，由 SDK 生成。

代价：批量写入要发多次请求；将来若要单请求批量，锚点语义要重新定义。
