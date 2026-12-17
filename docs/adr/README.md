# 架构决策记录

每条记录写清三件事：**决定什么**、**为什么**、**代价是什么**。这些是 Thinkback 在设计上的取舍，不是事后合理化。

记录按编号顺序追加，不修改已采纳的条目；推翻某条决定时新开一条并注明被取代者。

## 记忆与擦除

| # | 决定 | 代价 |
| --- | --- | --- |
| [0001](0001-erase-four-tier-and-engine-purge.md) | 擦除对外分四档声明：不可召回、逻辑删除、物理擦除、备份过期。前两档由服务保证，第三档在单副本下成立，第四档无机制故不宣称 | 绑定 mem0 内部表结构，因此固定 mem0 版本为 2.2.1；表结构对不上必须 fail-visible |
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

## 契约与存储

| # | 决定 | 代价 |
| --- | --- | --- |
| [0005](0005-global-round-id.md) | `round_id` 保持全局唯一 | — |
| [0007](0007-thinkback-owns-collection-schema.md) | Milvus collection 由 Thinkback 预建，mem0 接管 | — |
| [0011](0011-contract-replaces-in-place.md) | v2 契约直接替换现有端点，不并存 | 旧契约不留兼容层 |
