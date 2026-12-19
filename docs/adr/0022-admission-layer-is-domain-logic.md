# 召回准入层是领域逻辑，自研但留可插拔边界；不引入通用策略引擎

**Status:** implemented
**验收测试:** `tests/unit/test_admission_layer.py`; `tests/unit/test_recall_admission_e2e.py`; `tests/unit/test_api_dependency_wiring.py`

Thinkback 在召回路径上新增一层「**requester → 可召回集合**」的准入判定。该判定**自研**，不引入 OPA / Cerbos / Casbin 等通用策略引擎；但**判定逻辑必须放在可替换的边界内**，将来需要时可换实现。

## 背景

GateMem 基准把「多主体共享记忆下的访问控制」做成了正式指标（`MGS = U × (1−A) × (1−F)`），
而 OWASP **LLM08:2025 Vector and Embedding Weaknesses** 的风险 #2 明写：

> In multi-tenant environments where multiple classes of users or applications share the same
> vector database, there is a risk of **context leakage between users** or queries.

LLM08 的防护建议第 1 条是：

> Implement **fine-grained access controls and permission-aware vector and embedding stores**.
> Ensure strict logical and access partitioning of datasets in the vector database to prevent
> unauthorized access between different classes of users or different groups.

**这正是 Thinkback 最缺的一项**：`CONTEXT.md:34` 自认「命名空间不提供安全隔离，只防误用」。

## 候选方案与取舍

### 被否决：引入 OPA（open-policy-agent/opa）

> **与调研报告的关系**：`docs/research/oss-component-survey.md` §0 摘要 #3 与
> §10.1 #2 把 OPA 列为「**唯一值得引入的组件**」。**本条否决那个建议**，
> 并给出理由。该报告的 §11「矛盾与冲突」表漏了这条，是本条补上的。

**核实过的事实**（2026-12-16）：

| 项 | 值 |
| --- | --- |
| stars / 活跃 | 12,594★ / 2026-12-16（当日） |
| 许可 | Apache-2.0（`LICENSE` 文件） |
| **Python SDK** | **无官方 SDK**（`opa-python` 仓库不存在） |

官方只有 Go 二进制 + HTTP/REST API。想在 Thinkback（Python）里用，要么起 Go sidecar 走 HTTP，
要么用第三方绑定（`microsoft/regorus` 384★ / 2026-12-12 活跃；
⚠️ **无 PyPI 包**，需 `cargo xtask build-python` 自行构建；许可 MIT + 内嵌依赖另计）。

**否决理由**：

1. **准入判定是领域逻辑，不是通用策略**。「谁能看到谁的记忆」在医疗场景看
   `assigned_clinician` + `consent`，在办公场景看 `project_membership` + `delegation`。
   用 Rego 表达这些，规则会散到两个地方（`.rego` 与 `MemoryTypeSpec`），
   而 `MemoryTypeSpec` 已经是**配置驱动的可执行绑定**（13 个字段：
   `retention` / `classification` / `conflict` / `source_roles` / `review_required` /
   `recall_budget` / `extraction_prompt*`）。
2. **新增进程 + 新失败模式**。Rego 编译失败、sidecar 不可达、策略版本不匹配——
   都是新的运行时故障面。而准入判定出错的后果是**泄漏**（A 项直接归零，MGS 乘法归零）。
3. **调研报告最有力的一点未被回应**：它的 §9.4 论证「**决策日志 = ADR-0020 的证据链**」——
   即 OPA 的 decision log 可以直接充当擦除证明的来源。
   **本条的回答是**：Thinkback 的证明散列已按存储位置分列且可复算（ADR-0020 §3），
   而 OPA 的 `decision_logs` 在缓冲区满时**会丢最旧事件**（非持久），
   拿它当证据链等于把「可复算」降级为「尽力而为」——**与 ADR-0024「证明要可独立复核」
   的目标相反**。
4. **GateMem 的最佳 policy 基线证明「手写规则」也不是解**。`rag_policy.py` 用了
   1152 行领域规则，在 Education 上崩掉（55 种关系类型只认识 13 种，176/369 实例
   无规则覆盖）。**规则的完备性无法靠通用引擎保证，只能靠领域建模 + 评测。**

### 被否决：Cerbos / Casbin

- **Cerbos**（**Apache-2.0**，`LICENSE` 文件本体）：授权条件是 PDP/PEP 分离，
  Thinkback 的准入判定不需要这层分离。
  （**许可证说明**：调研报告 `oss-component-survey.md` 写「先验·未核：Apache-2.0」是对的；
  本 ADR 曾误写为 AGPL-3.0——已核实更正。**否决理由与许可证无关**。）
- **Casbin**：模型是「主体-资源-动作」的通用 ACL，而 GateMem 的判定是
  「主体-主体-关系-时间点」的**关系型**判定（`assigned_clinician` 是会变的）。

### 被采纳：自研 + 可插拔边界

## 决定

### 1. 准入判定自研，但放在独立接口后面

召回路径上的准入判定是一个**可替换的接口**，不是散在 `service.py` 里的判断：

```
RecallRequest(requester, query, scope)
        │
        ▼
  AdmissionLayer.admit(requester, candidates) -> 可召回的子集
        │
        ▼
  引擎检索 → 装配 → 响应
```

**接口的边界要求**（不规定实现，只规定形状）：

- 输入：请求者身份 + 候选记忆集合
- 输出：**子集**（而不是布尔「准/不准」——粒度是「哪几条可见」，不是「能不能访问」）
- **必须 fail-closed**：判定不可用时返回空集，不返回全集

### 2. 判定必须发生在 ANN 检索**之前**，不能是「取回后裁剪」

这是竞品对照得出的硬约束（`access-control-competitor-patterns.md` §5.1）：

> **不要**先用 `TOP_K` 取回再裁剪（那样会把 limit 名额浪费在越权记录上，裁剪后 limit 不够）。

OpenViking 的做法是把 ACL 做成**记录上的标量字段**
（`acl_mode` / `acl_direct_grants` / `acl_inherited_grants`），
从而能直接拼进向量查询条件，让过滤发生在 ANN 之前（`viking_vector_index_backend.py:4100`）。

**⇒ Thinkback 的准入条件若要落在 ANN 之前，它必须是**记忆记录上的可过滤字段**，
而不是一张独立的 ACL 表（独立表会迫使「取回后裁剪」或二次查库）。

**这一条与 ADR-0019/0021 的向量库分档直接相关**：能拼进过滤条件的后端
（Milvus / pgvector 都支持 metadata filter）都能满足；不支持的要在能力声明里体现。

### 3. 授权模型由调用方提供，Thinkback 不内置领域规则

GateMem 的 `entities.relationships` 表达「谁和谁是什么关系」，而
**「这个关系在这个时间点是否还成立」是领域知识**（医患关系会结束、委派会过期、
员工会离职）。

**⇒ Thinkback 不内置「医疗」「办公」这类规则**——那是 GateMem 基线
（1152 行手写规则）失败的地方。Thinkback 提供的是**承载授权模型的形状**：
关系 + 生效时间 + 作用域，由调用方（应用）填。

### 4. fail-closed 是硬要求，且要能测

两个真实泄漏面（来自竞品对照，必须避开）：

| 来源 | 泄漏 | Thinkback 的对应要求 |
| --- | --- | --- |
| OpenViking `semantic_processor.py:322-328` | 目录 `.overview.md` 聚合子节点摘要时 `ctx` 是 `bypass_acl=True`，检索时 ACL 只按目录 URI 判权 → **受限子目录的内容通过父目录摘要进上下文** | 任何**聚合产物**（摘要、摘要的摘要）都要经过准入判定，不能因「是聚合出来的」而绕过 |
| claude-mem `search-project-scope.ts:16` | 不传 project 时返回 `undefined` → **检索完全没有 project 条件** | **作用域过滤不能是可选参数**：缺失必须 fail-closed，不能退化为不过滤 |

**⇒ 两条要写成契约测试**，不是文档约定。

### 5. 引擎中立能力位要能表达「准入过滤发生在 ANN 之前」

ADR-0016 的 `EngineCapabilities` 增加一位（不是布尔，是位置约束）：

```
RETRIEVE_FILTERS_BEFORE_TOPK
```

含义：该引擎支持把过滤条件拼进检索查询，因此准入可以在 ANN 之前生效。
不支持的后端**必须**在能力声明里说清楚——此时准入只能「取回后裁剪」，
而这会吃掉 top-k 名额（这是真实的能力差异，不是实现瑕疵）。

## 代价

- **自研准入层的正确性只能靠评测保证**：没有通用引擎兜底。必须用 GateMem 这类
  公开基准做回归，而不是靠代码审查。
- **规则复杂度上升时要重新评估**：如果关系模型长到「需要通用策略表达」的程度
  （比如角色继承、条件组合、策略版本），本决定要重开。
- **能力位 `RETRIEVE_FILTERS_BEFORE_TOPK` 会暴露后端差异**：不支持的后端在
  GateMem 的 A 项上先天吃亏，这是事实，不是缺陷。
- **「授权模型由调用方提供」意味着 Thinkback 不接管授权正确性**：调用方填错关系，
  准入就放错。这是信任边界的重新划分——**必须在文档与契约里说清**，
  否则用户会以为 Thinkback 保证了隔离。

## 验证

- **fail-closed 测试**：准入判定不可用时返回空集（不是全集）。
- **作用域缺失测试**：不传 scope 时请求被拒（不是退化为不过滤）。
- **聚合产物测试**：摘要类内容同样过准入（不能因「聚合出来的」而绕过）。
- **ANN 前过滤测试**：能力位声明支持时，过滤条件出现在检索查询里（不是取回后裁剪）。
- **公开基准回归**：GateMem 的 A 项不随引擎切换而退化。
