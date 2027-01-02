# 架构决策记录

每条记录写清三件事：**决定什么**、**为什么**、**代价是什么**。这些是 Thinkback 在设计上的取舍，不是事后合理化。

记录按编号顺序追加，不修改已采纳的条目；推翻某条决定时新开一条并注明被取代者。

**状态口径**：`proposed`（提案）/ `accepted`（已采纳但未完全落地）/ `implemented`（已实现并有验收测试）/ `partially implemented`（关键路径已落地，仍有明确缺口）/ `superseded`（被后续 ADR 取代）。每条 ADR 的元信息表里写 `状态` 与 `验收测试`。

**索引计数**：45 份 ADR（0001–0045）加 README 索引；`implemented` 36 条，`partially implemented` 4 条（0018/0019/0026/0031），`accepted` 5 条（0021 分档判据已采纳，跨后端实测未完成；0036 审计哈希链已定口径，核验器与锚定已落地；0039 视觉宪法已改双面治理台，三处 Signature Moment 均已落地（U3 总览 Hero / U4 图谱 / U5 证据链）；0040 hindsight 接入准入过滤，存量引擎侧回填未落地；0041 向量库运维端口已立，默认后端未换），`proposed` 0 条，`superseded` 0 条。

## 记忆与擦除

| # | 决定 | 代价 |
| --- | --- | --- |
| [0001](0001-erase-four-tier-and-engine-purge.md) | 擦除对外分四档声明：不可召回、逻辑删除、物理擦除、备份过期。前两档由服务保证，第三档在单副本下成立，第四档无机制故不宣称 | mem0 适配器为清理 history 绑定 mem0 2.2.1 内部表结构（adapter 级约束，引擎本身可替换）；表结构对不上必须 fail-visible |
| [0006](0006-unreachable-before-physical-delete.md) | 到期记忆先抑制成不可达（保留记录与墓碑），物理删除是独立作业。两者不合并 | 存储占用在保留期内不会下降 |
| [0010](0010-retention-three-stages.md) | 保留期分三段执行 | — |

## 抽取与归属

| # | 决定 | 代价 |
| --- | --- | --- |
| [0008](0008-one-event-per-append.md) | 一次 append 收一条事件，幂等锚点就是事件 ID | 批量写入需多次调用，不引入批次 ID |
| [0012](0012-extraction-prompt-as-versioned-file.md) | 抽取指令随 profile 存放，文件名带版本 | — |
| [0014](0014-merge-extraction-prompts-service-side.md) | 抽取指令在服务侧拼接后传给引擎 | — |
| [0015](0015-engine-silent-failure-and-attribution.md) | 引擎静默失败必须可见，事实归属需校验（P0） | — |
| [0009](0009-policy-version-on-every-memory.md) | 每条记忆记录产生它的策略版本 | — |

## 检索与分类

| # | 决定 | 代价 |
| --- | --- | --- |
| [0002](0002-classification-authority.md) | 数据分类的判定权在服务端 | — |
| [0003](0003-engine-score-is-relative.md) | 引擎分数只在同一次查询内可比 | — |
| [0004](0004-chinese-bm25-before-filter-removal.md) | 中文词命中先于硬过滤下线 | — |
| [0013](0013-context-view-is-structured.md) | 上下文视图是分段结构化的，不是自由文本 | — |

## 引擎与接入

| # | 决定 | 代价 |
| --- | --- | --- |
| [0016](0016-engine-pluggable-and-capability-declaration.md) | 引擎可插拔：能力声明 + 引擎中立端口，擦除档位由服务层判定 | 约 900–1350 行改动；引擎从 1 个变 2 个后擦除降级有两套路径要测 |
| [0017](0017-hindsight-deployment-baseline.md) | Hindsight 接入的部署基线（原文不留引擎侧、抽取失败显性、必须鉴权） | 丢失部分 LLM 可观测性；`DELETE_WITH_DOCUMENT` 有 0.5s 竞态，靠 trace 保留期兜底 |
| [0018](0018-multilingual-three-axes.md) | 多语言是三条独立的轴（抽取保持源语言 / 检索分词集合级绑定 / 内容判定按语言分派策略） | 换语言要重建集合；英文策略从零写；日语本阶段不做（声明过的缺口） |
| [0019](0019-vector-store-pluggable.md) | 向量库可插拔，不绑定 Milvus（Milvus / Qdrant / pgvector / Weaviate 分档支持） | BM25 质量随后端变化（须补跨后端一致性评测）；pgvector 无 BM25 时召回退化 |
| [0020](0020-proof-based-memory-contract.md) | 定位从「治理控制平面」改为「记忆的可证明契约层」：治理变成对外可见的证明 | 四档落地是真工程（当前实现只有三值）；证明格式要先定；多租户仍落后 |
| [0021](0021-vector-store-tiering-by-chinese-substring.md) | 向量库分档的判据是「中文子串能否命中」，不是「有没有 BM25」（取代 0019 的分档表） | pgvector 的词法通道存在但中文恒不命中；切 pgvector 的三条修法都悬置；结论依赖当前 11 行的数据量 |
| [0022](0022-admission-layer-is-domain-logic.md) | 召回准入层是领域逻辑，自研但留可插拔边界；不引入 OPA 等通用策略引擎 | 规则复杂度上升时需要重新评估；准入判定的正确性只能靠评测保证 |
| [0023](0023-recall-response-action-semantics.md) | 召回响应带四态动作语义（answer / answer_redacted / refuse / no_memory）；拒绝时不得复述受保护内容 | 对外契约变更（ADR-0011 不并存）；动作由调用方决定，Thinkback 只给建议；`filtered_out` 计数本身也可能泄漏规模 |
| [0024](0024-erase-verifier-as-independent-scanner.md) | 擦除扫描器独立可运行（同源不同进程），证明标明等级（服务自报 vs 可独立复核） | 要引擎暴露按 scope 计数接口；扫描器与服务须同机或共享卷（只能同源复算，非异地）；合规必要性被证伪，价值降为信任特征 |
| [0025](0025-revised-positioning-verifiable-not-compliance.md) | 定位修订（修订 0020 的商业化论证）：治理是准入条件不是采购项；「可证明」降为信任特征；锚点用 OWASP + GateMem 两个 | 卖点措辞要全面改（不用「合规」）；两个锚点比一个难讲；放弃「GateMem 第一」的话术 |
| [0026](0026-processing-stopped-erase-state.md) | 擦除新增第五档 `processing_stopped`：「停止除存储外的处理」，这才是 PIPL 第 47 条要求的状态（第四档 `backup_expiry` 不是） | 破坏性契约变更；实现要求召回/摘要/实体/索引每条路径都尊重标记，漏一处即宣称失败；本条只定语义 |
| [0027](0027-session-erase-misses-sibling-facts.md) | 按会话/按条擦除也必须删掉同源兄弟事实（同一轮抽取出的多条事实中没进 PG 索引的那些），否则 Milvus 向量与 mem0 history 里仍留明文 | 端口要加「按来源引用查引擎侧记录」能力；SESSION 擦除耗时变长；契约脚本要补同源兄弟断言；本条只定语义 |
| [0028](0028-decay-must-not-block-retention-purge.md) | decay 跳过已到期的行：它抑制（SUPPRESSED）会让保留期作业再也看不到那条记录，数据无限期留存 | decay 候选集变小；已到期记忆在宽限期内状态仍是 ACTIVE（不可达靠过期过滤，不靠状态位） |
| [0029](0029-admission-layer-and-action-semantics-implementation.md) | 准入层与四态动作语义的落地形态：ACL 扁平化成单个受众令牌（mem0 的 Milvus 只认顶层标量等值）、准入过滤落成「每组一次查询」、L2 摘要要带受众标签（需迁移）；**审核后的修订**：本地槽位回填也过准入、「没传 requester」改 fail-closed、生产接线装上准入层、gRPC 响应补四态与计数、`answer_redacted` 变为可达 | 标量等值后端上一次召回变 N 次引擎查询；一条记忆只能一个受众；升级前的历史数据在准入开启时不可见 |
| [0030](0030-trusted-requester-and-group-binding.md) | 召回请求者与组可选绑定到网关注入头；MCP 用启动参数绑定；校验但不覆盖；合法代理不要求请求者等于归属者 | 网关与组目录仍是信任根；attributes 不在当前绑定范围；默认内网兼容行为不变 |
| [0031](0031-trusted-identity-default-policy.md) | 受信身份不做单一全局默认：按部署形态分档（内网自托管可留空，插件形态必须配），安全缺口从配置项注释提到部署文档正文 | 仍需读部署文档才知道要配；“插件形态”无机器可读判据；真正的强制手段需部署形态显式声明 |
| [0032](0032-english-grounding-values-and-proper-nouns.md) | 英文接地判定只看确定值与专有名词（修订 0018 §3）：把实现补到 0015 §2 写明的口径 | 内容词编造不再由本门禁拦（等英文槽位词表）；放行率 39%，残余拒绝含真幻觉；证据基线（当轮 vs 抽取器窗口）待对齐 |
| [0033](0033-admission-default-policy.md) | 准入层开着就必须有可信身份源（配置校验，不配则启动失败）：把 ADR-0031 的「插件形态必须配」从文档口径落成机器可校验的约束 | 开准入的部署必须先配可信头；存量默认行为不变；存量数据要先补受众标签（迁移已落地，引擎侧待端口加能力） |
| [0034](0034-benchmark-stance-governance-only.md) | 不竞争代理记忆能力基准，只在治理维度评测：ADR-0025 §3 的执行（对外口径 + 防漂移门禁） | 放弃一个更好讲的能力分数；四域数字永久标注适用范围而不重跑（会越来越旧）；混合召回未经外部基准验证 —— 缺口由现有治理门禁承担并明说 |
| [0035](0035-governance-benchmark-external-reproducibility.md) | 治理评测的外部可复核性：规范形态（剥掉 run_id/时间戳/耗时）+ 入库参考产物 + 第三方入口（`--canonical-out` / `--compare-canonical`） | 参考产物会过期（由契约测试变成本地红灯提醒人工更新）；规范形态只抹 UTC 时刻，其它不稳定内容会暴露出来；真实栈评测仍不可逐字复现（LLM 随机性 + 外部服务漂移），本条不碰 |
| [0036](0036-admin-audit-hash-chain.md) | 治理审计账本加哈希链 + 库外 HMAC 锚定：链查「哪一条被改过」，锚查「整链有没有被换过」；无锚时核验结论是 `unverifiable` 不是 `verified` | 锚文件是新的运维对象（必须在库外，密钥在另一处）；锚随审计量线性增长且未做轮转；审计写入被串行化；历史行不参与链（那段历史仍无保护） |
| [0037](0037-admission-default-bootstrap-policy.md) | 准入默认策略修订（ADR-0033 §1 不变、§2 修订）：**全新部署默认开、存量升级保持关**，判据用「业务表里有没有数据」（不引入部署档概念）；显式切换走 `thinkback-admin migrate-admission --yes` | 开关不再纯靠环境变量（三个来源要理解优先级）；新部署必须配可信头才能起来（内网自托管形态也要显式配）；引擎侧无法核对，只报告不门禁 |
| [0038](0038-extraction-ownership-default.md) | 抽取权收回为默认路径：own 抽取默认、mem0 降为嵌入与检索；判据是「可归因」不是「更强」；三步不可颠倒（实际依赖顺序为 **2 → 1 → 3**：先建回归集与硬地板 → 再补 rerank → 最后切默认），保留 `MEMORY_EXTRACTION_MODE=mem0` 一键回退（**不是** `MEMORY_ENGINE=mem0`：前者换「谁抽」，后者换「哪个引擎做存储」） | 短期可能多一次 LLM 调用；失去 mem0 实体链接（由 rerank 与回归集覆盖）；抽取指令与类型策略要自己维护 |
| [0039](0039-visual-constitution-dual-surface.md) | 视觉宪法改为「专业骨架 + 震撼舞台」：双面治理台（骨架面高密度零干扰 / 舞台面允许受控视觉预算）；解禁弹簧（限四类直接操作）、局部辉光（两个装饰 token）、多 GPU 场景（预算制）、入场编排与共享元素转场；三处视觉高潮写成可验收规格 | 宪法变长且新增「面」的概念；装饰 token 需审计；多画布成为需登记的负债；本条只定宪法，三处舞台的实现是 U3/U4/U5 |
| [0040](0040-hindsight-admission-tag-mapping.md) | Hindsight 接入准入过滤：`acl_audience` → item-level `tags`，`recall` 用 `tag_groups`（`any_strict` + `resolve=exact`）让过滤进 SQL 的 `WHERE`（ANN 之前），然后**才**打开 `RETRIEVE_FILTERS_BEFORE_TOPK`；`acl_redact` 不映射，metadata 里照常保留 audience 供服务层兜底 | 存量 hindsight 数据没有 tags ⇒ `any_strict` 下不可见（fail-closed）⇒ 切准入前须回填，而端口仍缺「只改 tags」入口；token 生成与 tag 映射分处两文件，须保持同步 |
| [0041](0041-vector-store-admin-port.md) | 向量库运维动作抽成 `VectorStoreAdmin` 端口（ADR-0019 §1 落地）：独立核验器按后端分派、不再写死 pymilvus；「中文全文检索必须可用」落成后端能力声明；mem0 的 scope 拼法收成一份定义 | 多一层间接；端口实现目前只有 Milvus；运维动作尚未接进服务启动路径；兼容参数留两个入口 |
| [0042](0042-entity-fact-edges.md) | 实体-事实边：把「这条事实讲哪个实体」从文本里升格为显式的边（落 PG `ins_memory_entity_edge`），实体从**属性名**起步不做自由文本消歧；顺带解决「中文垂类属性无冲突键」这个已知缺陷 | 多一张表多一次写入；边写失败**不阻断**事实写入（边是派生的、事实才是权威，失败的边可由重建补齐）；边的存在依赖抽取指令的格式约定，指令改了要重建边 |
| [0043](0043-trust-tier-propagation.md) | 信任分层传播：不可信来源的记忆**降级但不消失** —— 信任等级由服务端按来源推导（不接受调用方覆盖），信任作为召回**排序分组**（同组内相关性别变，不降权改分），隔离态不进召回，召回项带 `trust_level` 标注 | 排序键多一位（可忽略）；存量缺 `trust_level` 的记忆按**可信**处理（一律降级是行为突变不是治理）；隔离态的记忆在召回里「消失」，运维需从治理台的 `quarantined` 字段看得到 |
| [0044](0044-l3-background-consolidation.md) | L3 后台巩固：多条原子事实 → 一条更高层观察；后台任务（append 后 `maybe_submit` + 时间门控 + 单并发保护），**不在写入路径里同步跑**；判据是「同类型 + 同冲突键达阈值」而非 LLM 聚类（判据确定 ⇒ 同一份数据每次触发同样的巩固）；观察是普通 L3 记忆且不再参与下一轮巩固，构成关系复用 ADR-0042 的边表 | 可溯源深度有限：「观察 → 原文」是**两跳**（治理台现在只显示原子事实的反链）；观察与原子事实并存（巩固不删原子事实，召回可能同时命中两者）；每次巩固每组一次 LLM 调用 |
| [0045](0045-graphiti-feasibility-verification.md) | Graphiti 适配器可行性验证：结论**不接为适配器**，只借鉴图算法；ADR-0015 的 `group_id` 理由已过期（#2254 于 2026-12-08 关闭、1.0 起必填）但四条**与 group_id 无关**的结构性不匹配成立（强制图数据库、无改单条 API、按 episode 删而非按 ID 擦除、图结构无法在扁平端口下无损表达）；同时撤回 spec §15「明确不做：接入第三个引擎」改为按端口契约逐项验证 | 承认了一次判断的修正（把它写明比让它悄悄留在 ADR 里更好）；将来若要接，需先做「图模型 → 扁平端口」的**有损适配说明**并明确 `update` 与 `SCOPED_ERASE` 的降级口径 —— 那是新决策不是本条 |

## 契约与存储

| # | 决定 | 代价 |
| --- | --- | --- |
| [0005](0005-global-round-id.md) | `round_id` 保持全局唯一 | — |
| [0007](0007-thinkback-owns-collection-schema.md) | Milvus collection 由 Thinkback 预建，mem0 接管 | — |
| [0011](0011-contract-replaces-in-place.md) | v2 契约直接替换现有端点，不并存 | 旧契约不留兼容层 |

## 状态与验收证据映射（2026-12-19）

| ADR | 状态 | 验收证据 |
| --- | --- | --- |
| 0001 | implemented | `tests/unit/test_erase_proof.py`、`tests/unit/test_memory_service.py`、`tests/script/real_mem0_erase_verification.py` |
| 0002 | implemented | `tests/unit/test_classification_contract.py`、`tests/unit/test_service_gap_batch6_privacy.py` |
| 0003 | implemented | `tests/unit/test_mem0_engine_adapter.py`、`tests/unit/test_service_core_decisions.py` |
| 0004 | implemented | `tests/unit/test_memory_service.py`、`tests/unit/test_milvus_collection.py` |
| 0005 | implemented | `tests/unit/test_memory_contracts.py`、`tests/unit/test_integration_contract.py` |
| 0006 | implemented | `tests/unit/test_memory_retention.py`、`tests/unit/test_memory_decay.py` |
| 0007 | implemented | `tests/unit/test_milvus_collection.py`、`tests/unit/test_eval_collection_isolation.py`、`tests/unit/test_memory_mirror_window.py` |
| 0008 | implemented | `tests/unit/test_memory_contracts.py`、`tests/unit/test_mcp_idempotency_contract.py` |
| 0009 | implemented | `tests/unit/test_memory_type_policy.py`、`tests/unit/test_service_gap_batch6_privacy.py` |
| 0010 | implemented | `tests/unit/test_retention_contract.py`、`tests/unit/test_retention_three_stages_e2e.py` |
| 0011 | implemented | `tests/unit/test_api_docs.py`、`tests/fuzz/test_openapi_contract.py` |
| 0012 | implemented | `tests/unit/test_memory_type_policy.py`、`tests/unit/test_domain_gap_closure.py` |
| 0013 | implemented | `tests/unit/test_l2_refresh_decisions_contract.py`、`tests/unit/test_recall_policy.py` |
| 0014 | implemented | `tests/unit/test_domain_gap_closure.py`、`tests/unit/test_memory_type_policy.py` |
| 0015 | implemented | `tests/unit/test_l3_write_verification.py`、`tests/unit/test_attribution_wiring.py` |
| 0016 | implemented | `tests/unit/test_engine_capabilities.py`、`tests/unit/test_mem0_engine_adapter.py` |
| 0017 | implemented | `tests/unit/test_hindsight_deployment_contract.py` |
| 0018 | partially implemented | `tests/unit/test_language_capability_matrix.py`、`tests/unit/test_memory_contract_honesty.py`、`tests/unit/test_language_judgment_dispatch.py` |
| 0019 | partially implemented | `tests/unit/test_engine_capabilities.py`、`tests/unit/test_milvus_collection.py` |
| 0020 | implemented | `tests/unit/test_erase_proof.py`、`tests/unit/test_erase_backend_verification.py` |
| 0021 | accepted | `tests/unit/test_language_capability_matrix.py` |
| 0022 | implemented | `tests/unit/test_admission_layer.py`、`tests/unit/test_recall_admission_e2e.py` |
| 0023 | implemented | `tests/unit/test_admission_layer.py`、`tests/unit/test_recall_admission_e2e.py` |
| 0024 | implemented | `tests/unit/test_erase_proof.py`、`tests/script/real_mem0_erase_verification.py` |
| 0025 | implemented | `tests/unit/test_doc_drift_contract.py` |
| 0026 | partially implemented | `tests/unit/test_erase_proof.py`、`tests/unit/test_processing_stopped_paths.py` |
| 0027 | implemented | `tests/unit/test_erase_sibling_facts.py`、`tests/script/real_mem0_erase_verification.py` |
| 0028 | implemented | `tests/unit/test_memory_decay.py`、`tests/unit/test_retention_three_stages_e2e.py` |
| 0029 | implemented | `tests/unit/test_recall_admission_e2e.py`、`tests/unit/test_memory_grpc.py` |
| 0030 | implemented | `tests/unit/test_trusted_user_binding.py`、`tests/unit/test_mcp_server.py`、`tests/unit/test_memory_api_error_paths.py` |
| 0031 | partially implemented | `tests/unit/test_trusted_user_binding.py`、`tests/unit/test_env_centralization_contract.py`、`tests/unit/test_doc_drift_contract.py` |
| 0032 | implemented | `tests/unit/test_language_judgment_dispatch.py`、`tests/unit/test_attribution.py`、`tests/unit/test_attribution_wiring.py` |
| 0033 | implemented | `tests/unit/test_admission_default_policy.py`、`tests/unit/test_access_grant_migration.py`、`tests/unit/test_repository_contract.py` |
| 0034 | implemented | `tests/unit/test_benchmark_stance_contract.py`、`docs/research/2026-12-22-gatemem-real-stack-evaluation.md` §6.6.1.1 |
| 0035 | implemented | `tests/unit/test_governance_benchmark_reproducibility.py` |
| 0036 | accepted | `tests/unit/test_audit_chain.py`、`tests/unit/test_repository_contract.py` |
| 0037 | implemented | `tests/unit/test_admission_policy_bootstrap.py`、`tests/unit/test_admission_default_policy.py`、`scripts/verify_b2_admission_policy_pg.py` |
| 0038 | implemented | `tests/unit/test_rerank_wiring.py`、`tests/unit/test_recall_policy.py`、`tests/unit/test_extraction_regression.py`、`tests/unit/test_own_extraction_wiring.py`、`tests/unit/test_api_dependency_wiring.py`、`tests/script/eval/check_extraction_floor.py`、`tests/script/eval_extraction_mode_ab.py` |
| 0039 | accepted | `web/src/design-constitution.test.ts`、`web/src/visual-determinism.test.ts` |
| 0040 | accepted | `tests/unit/test_hindsight_admission_tags.py`、`tests/unit/test_hindsight_adapter.py` |
| 0041 | accepted | `tests/unit/test_vector_store_admin.py`、`tests/unit/test_verify_erase_cli.py` |
| 0042 | implemented | `tests/unit/test_entity_edge_extraction.py`、`tests/unit/test_memory_entity_edge_repository.py`、`tests/unit/test_memory_entity_edge_schema.py`、`tests/unit/test_entity_edge_service_wiring.py`、`tests/unit/test_entity_edge_api.py`、`scripts/verify_b7a_entity_edge_pg.py` |
| 0043 | implemented | `tests/unit/test_trust_levels.py`、`tests/unit/test_trust_recall_contract.py`、`tests/unit/test_recall_policy.py` |
| 0044 | implemented | `tests/unit/test_consolidation.py`、`tests/unit/test_memory_consolidator.py` |
| 0045 | implemented | `tests/unit/test_graphiti_feasibility_contract.py` |

## 状态与证据映射说明

- 0017 的引擎适配器本体不在当前树中，但部署基线、ConfigMap 与测试契约已落地；因此状态按「部署契约已实现」记录，不宣称 Hindsight 端到端跑通。
- 0018 的抽取保持源语言、集合 analyzer 可配置、语言能力矩阵与英文内容判定已落地；日语判定保持声明的不支持（跳过判定）；多语言运行时评测仍未完成，故为 `partially implemented`。
- 0019 的引擎中立端口与能力声明已落地；mem0 向量库配置仍固定 `milvus`，其他后端适配与跨后端一致性评测未落地，故为 `partially implemented`。
- 0021 的分档判据已采纳并取代 0019 的分档表；pgvector/多后端实测待补，故为 `accepted`。
- 0026 的 `stop_processing` 标记、召回/decay/冲突/取代/重建过滤、证明字段与独立核验覆盖已落地；归档通道（移入独立存储）未实现、真实栈独立核验未验证，故为 `partially implemented`。
- 0031 定**口径**（按部署形态分档）与文档表述：`trusted_user_header` 默认仍为空，内网部署升级后不会 403。ADR-0033 已落地其中「准入层那条路」的强制手段（开准入必须配可信身份源），但「开了准入没配 `TRUSTED_USER_HEADER`」那一档仍未强制，故为 `partially implemented`。
- 0033 已定「开准入 ⇒ 必须配可信身份源」并实现（配置校验 + 存量数据回填迁移）。**未完成**：引擎侧回填需要 `MemoryEngine` 端口加 metadata 写能力（现有 `update()` 只改正文）—— 该缺口已记在 ADR-0033 §未决，不影响本条已落地的强制手段，故为 `implemented`。
- 0034 已定「不竞争代理记忆能力基准，只在治理维度评测」并实现（中英 README 立场表述 + 防漂移门禁 + 四域数字的适用范围标注）。**未完成**：混合召回未经外部基准验证（缺口由现有治理门禁承担），故为 `implemented`。
- 0036 已定「审计链 + 库外锚」并实现（链计算、库外 HMAC 锚定、`thinkback-verify-audit`、`GET /admin/api/audit/verify`）。**未完成**：PG 真实库上的 advisory lock 并发写路径与 Alembic 迁移在真实 PG 上的应用未实测（测试覆盖 SQLite 与内存实现），故暂为 `accepted`。
- 0037 已定「全新部署默认开准入、存量升级保持关」并实现（`ins_runtime_policy` 持久策略、「业务表有没有数据」判据、`thinkback-admin migrate-admission`）。真实 PostgreSQL 上三条路径已实测（全新库 ⇒ `bootstrap/True`、存量库 ⇒ `upgrade/False`、CLI 打开后重跑迁移不冲掉 `cli/True`），故为 `implemented`。
- 0039 已定「专业骨架 + 震撼舞台」并改完宪法（`DESIGN.md` §1/§2/§4/§6/§7/§8 + 装饰 token + 契约测试）。三处 Signature Moment 均已落地（U3 总览 Hero 整舱化 / U4 会教人的图谱 / U5 证据链光路，见 ADR-0039「进度」段与验收测试清单）。
- 0040 已定「hindsight 接入准入过滤」并实现（tags 映射、`tag_groups` 过滤、能力位打开、测试覆盖）。**未完成**：存量 hindsight 数据的引擎侧 tags 回填未落地（端口仍缺「只改 tags」入口，ADR-0033 §3.1 未决），故为 `accepted`。
- 0041 已定「向量库运维端口 + 核验器按后端分派」并实现（`VectorStoreAdmin` 端口、Milvus 实现、能力声明含中文全文检索、核验器不再写死 pymilvus、mem0 scope 收成一份定义）。**未完成**：端口实现目前只有 Milvus、运维动作尚未接进服务启动路径、默认后端未换（沿用既有实测评估的「现在不是切换时机」），故为 `accepted`。
- 0045「Graphiti 可行性验证」**已完成**（规格 §2.2 A6 / B8）：**不接为适配器**。ADR-0015 的 group_id 理由**确已过期**（#2254 于 2026-12-08 关闭，1.0 起必填），但该理由过期 ≠ 结论被推翻 —— 重查后的四条否决理由：强制图数据库、无改单条 API、按 episode 删而非按 ID 擦除、图结构无法在扁平端口下无损表达。**同时撤回** spec §15「明确不做：接入第三个引擎」的笼统表述，改为按端口契约逐项验证。
- 0044「L3 后台巩固」**已实现**（规格 §4 c，B7(c)）：多条原子事实 → 一条更高层观察。**后台**整理（照 decay sweeper 模式：时间门控 + 单并发）；触发判据是**确定性**的（同一 `memory_type` + 同一冲突键达阈值，不是「LLM 觉得像」）；观察是普通 L3 记忆（能召回、能删除），但**不再参与下一轮巩固**（防「观察叠观察」）；构成关系落在`ins_memory_entity_edge`（`entity_kind='observation_of'`，复用 B7(a) 的表，不新增表）。**开关 `MEMORY_CONSOLIDATION_ENABLED` 默认 `false`** —— 后台调 LLM 并产生新记忆是行为变更，默认关，显式开启。
- 0043「信任分层传播」**已实现**（规格 §4 b，B7(b)）：等级词表收在 `domain/trust.py`（trusted / untrusted / quarantined / system，单一真相）；**信任作为排序分组**（第一键，可信优先，组内相关性不变 —— 不用乘性降权，降权会编造分数语义）；隔离态**不进召回**、不可信仍召回但靠后；召回项带上 `trust_level` 标注（治理信息不透明等于没有治理）。存量数据缺等级按可信处理（不做行为突变）。
- 0042「实体-事实边」**已实现**（规格 §4 a，B7(a)）：实体从**属性名**起步（per-type 抽取指令已保证的 `属性名：值` 格式，零新增抽取成本），边落 PG 新表 `ins_memory_entity_edge`（不引图数据库），边是**派生数据**（不参与删除的权威判据、事实删除时同一事务里一起消失、写失败不阻断事实写入）。图谱页已接入第四类边（`attribute`，提交 `a23a243`，通过 `/admin/api/entity-edges`）。
- 0038「抽取权收回为默认路径」**三步全部落地**（B5 落第 1、2 步；B6 落第 3 步）：第 1 步引擎重排分进 L3 排序键（开关默认关）；第 2 步确定性抽取回归集 + 硬地板（接进 `make eval`）；第 3 步 own 抽取切默认（`MEMORY_EXTRACTION_MODE`，默认 own，一键回退 = 改环境变量）。真实栈 A/B（16 条半导体语料）own 与 mem0 的覆盖率 / 空抽率 / 中文合规打平，own 更快（29.7s vs 38.4s）。
- 这轮 GateMem 离线 stub 结果见 `docs/report/gatemem-offline-stub/medical/`；它是协议接线验证，不是 LLM-judge 榜单成绩。
