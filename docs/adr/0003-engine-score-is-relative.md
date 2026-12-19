# 引擎分数只在同一次查询内可比

**Status:** implemented
**验收测试:** `tests/unit/test_mem0_engine_adapter.py`; `tests/unit/test_service_core_decisions.py`


Mem0 的融合分分母随本次查询是否命中 BM25 而变，所以 Thinkback 只把引擎分当作同一次召回内的相对排序键，不当阈值用，也不跨查询比较。服务层可以叠加有业务含义的信号重排（当前事实优先、信任等级、数据分类、类型预算），但不重写引擎分数的量纲，也不自建一套事实排序分取代引擎。

代价是引擎的最终分不能直接暴露给调用方做阈值判断。为此后端需要透传 mem0 的 `explain` 开关，否则 BM25 与 entity 的分解在服务侧不可观测。
