# v2 契约直接替换现有端点，不并存

**Status:** implemented
**验收测试:** `tests/unit/test_api_docs.py`; `tests/unit/test_api.py`; `tests/fuzz/test_openapi_contract.py`

业务面端点直接换成 `/v2/memory/*`，旧路由撤掉，不留兼容版本期。

理由：服务从未上线，没有任何真实接入方，并存只会让两套语义各自漂移，最后没人说得清哪套是契约。契约的变更历史留在 git 里，比留一个废弃路由有用。

代价：以后再改契约就没有退路，只能靠版本前缀再开一层。
