# round_id 保持全局唯一

**Status:** implemented
**验收测试:** `tests/unit/test_memory_contracts.py`; `tests/unit/test_integration_contract.py`


写入的幂等锚点是调用方提供的全局唯一 round_id，不改成 namespace、user、session 的复合键。约束写进公开 schema 与 SDK，由 SDK 负责生成 UUID。

理由：复合键要改请求指纹算法，而指纹是已落库哈希，改算法会让升级前的轮次重放时误报冲突，需要配数据迁移。若后续确有企业助手只能提供会话内局部 ID，另立项处理复合键。
