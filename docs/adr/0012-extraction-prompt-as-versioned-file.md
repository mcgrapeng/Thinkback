# 抽取指令随 profile 存放，文件名带版本

**Status:** implemented
**验收测试:** `tests/unit/test_memory_type_policy.py`; `tests/unit/test_domain_gap_closure.py`; `tests/unit/test_shipped_profile_contract.py`

抽取指令放在 `profiles/<namespace>/prompts/` 下，profile 引用相对路径，文件名带版本（如 `process_preference.v3.md`），记忆记录里存这个版本号。

理由：放数据库要多一套编辑面、版本与权限，收益只是省一次发版；放代码常量则每个垂类都要改代码，违背配置化的目标。按类型区分指令是引擎支持的能力（每次写入可带抽取指令），把指令变成可版本化的文件才能在策略变更后解释每条记忆。

代价：新增或修改指令要随配置一起发布，不能在线编辑。
