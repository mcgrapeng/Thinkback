# 实体-事实边：把「这条事实讲哪个实体」从文本里升格为显式的边（执行规格 §4 a）

**Status:** implemented
**验收测试:** `tests/unit/test_entity_edge_extraction.py`; `tests/unit/test_memory_entity_edge_repository.py`; `tests/unit/test_memory_entity_edge_schema.py`; `tests/unit/test_entity_edge_service_wiring.py`; `tests/unit/test_entity_edge_api.py`; `scripts/verify_b7a_entity_edge_pg.py`

本条是执行规格 §4 a 的落定：**最小形态**的实体-事实边，落在 PG。

**先解决「中文垂类属性无冲突键」这个已知缺陷**
（`_report_unresolvable_conflict_key` 现在只报 warning 不解决），顺带给图谱页
提供**真实关系边**。

**明确不做**（追了会偏离定位）：不引图数据库（pgvector + PG 边表够用）、
不做自由文本实体消歧、不做知识图谱推理。

## 背景

Thinkback 的 L3 事实是**扁平**的：一行 `ins_memory`，一个 `memory_text`。
「这条事实讲哪个实体」只能从文本里**猜**：

| 场景 | 现在的做法 | 后果 |
| --- | --- | --- |
| 冲突键 | `_conflict_key` 从文本解析 `属性名：值` 的属性名 | 算不出 ⇒ overwrite 策略是空配置（旧值不被覆盖） |
| 图谱页 | 前端从 `memory_text` + metadata **推导**出 user / slot / source 三类节点 | 推导不出「这条事实的属性是什么」⇒ 图上只有属主、槽位、来源会话 |
| 垂类属性 | 「制程节点」「常用机台」不在 P0 槽位语义内 | 落到属性名兜底，靠 per-type 抽取指令保证格式 —— 格式一变，冲突键就失效 |

三个问题同一个根：**实体关系是隐式的**。文本是给人读的，关系是给机器用的；
把关系寄存在文本里，格式一变关系就断，而且**没人能查**（运维看到的是
「新旧两条并存」，不是「这个类型的覆盖机制是空配置」）。

## 决定

### 1. 实体从「属性名」起步，不做自由文本实体解析

边的来源是 **per-type 抽取指令已经保证的 `属性名：值` 格式**
（`extract_attribute_name` 已在用，冲突键就靠它）。

为什么不做自由文本实体解析（mem0 的 entity linking 那条路）：
- 那需要**中文实体消歧**（「张工」是同一个人吗？「3nm」是节点还是产品型号？）——
  这是另一个量级的工程，且没有客观判据（没有标准答案可对）。
- 属性名口径是**抽取指令的一部分**（可读、可审计、可改），不是模型猜的。

**代价**：只有写成 `属性名：值` 的事实有实体边，自由句没有。
这与现状一致（冲突键本来也只对这种格式有效），但现在**看得见了**。

### 2. 边落在 PG 的新表里，不落在图数据库

```python
class MemoryEntityEdgeRecord(Base):
    """实体-事实边：一条事实讲哪个实体。"""

    __tablename__ = "ins_memory_entity_edge"
```

理由：pgvector + PG 边表够用（规格明说）。引入图数据库会把「可核验、可删除、
可溯源」这三条承诺变成「依赖另一个系统的承诺」—— 擦除证明与审计链都要
重新做一遍跨系统的核验。

**边是派生数据**：它从 `memory_text` + `memory_type` 推导，可重建。
所以它**不参与**删除的权威判据（删除以 `ins_memory` 为准），
但它**必须**跟着删除一起消失 —— 否则图上会留下指向已删事实的边。

### 3. 实体节点的作用域与事实一致

边带 `user_id` + `memory_scope_id`（与 `ins_memory` 同口径）。不同作用域的
同名实体是**不同实体** —— 跨作用域连边会把两个租户的事实混成一条关系。

### 4. 冲突键与实体边同源，但不互相依赖

冲突键（`_conflict_key`）与实体边都从属性名来，但**各算各的**：

- 冲突键决定「谁覆盖谁」，是**写入路径**的裁决，必须与写入原子。
- 实体边是**派生关系**，是写入后的投影。

让边反过来影响写入裁决，就等于让派生数据参与权威判据 —— 派生数据出错时
会错在**不可逆**的覆盖动作上。

### 5. 边依赖 per-type 抽取指令 —— 没有指令就没有边

属性名的可信度**来自指令**：指令规定事实写成 ``<属性名>:<值>``，属性名才是
事实的语义边界。没有指令时，事实文本形状不受约束，从中抽属性名是**猜**。

所以：

| 部署形态 | registry 来源 | 有边吗 |
| --- | --- | --- |
| 生产（加载 profile） | `load_registry(profile_dir, namespace)` ⇒ 带指令正文 | ✅ 有 |
| 开发（无 profile 文件） | `default_registry()` ⇒ 指令正文为空 | ❌ 没有 |

**这是有意的**：默认 registry 下硬抽属性名会得到垃圾边（「用户负责」这种），
而垃圾边比没边更误导。

**代价要知道**：边表建好却没有边，通常是「这个 namespace 没加载 profile」。
这不是 bug，是「事实文本形状没被规定」的正确表现 —— 排查时看
`_warn_inert_conflict_policies` 的同类告警（它报的是「声明了 overwrite 却
算不出冲突键」，与「没有边」同源）。

## 代价

- **多一张表、多一次写入**：每条带属性名的事实多一行边。
- **背压**：写入路径多一个失败点（边写失败要不要阻断事实写入？⇒ **不阻断**，
  边是派生的，事实才是权威；失败的边记日志，可由重建补齐）。
- **格式依赖**：抽取指令的格式约定是边存在的前提 —— 指令改了要重建边。

## 与其它 ADR 的关系

- **ADR-0015（抽取归属）**：本条是它的延伸 —— 归属解决「这条事实属于谁」，
  本条解决「这条事实讲哪个实体」。
- **ADR-0039 §8.2（会教人的图谱）**：图谱页的搜索/问答面板需要**真实**关系边
  才有内容可搜（U4 先用推导出来的三类边，本条落地后接入第四类）。
- **ADR-0036（审计哈希链）**：边是派生数据，**不进**审计链（审计链记的是
  权威动作；重建边不是权威动作）。

## 验收测试（已落地）

- 属性名为 `属性名：值` 格式的事实 ⇒ 落一条边；自由句 ⇒ 不落边。
  （`tests/unit/test_entity_edge_extraction.py`、
  `tests/unit/test_entity_edge_service_wiring.py`）
- 边的作用域与事实一致（跨作用域不连边、跨用户不连边）。
  （`tests/unit/test_memory_entity_edge_repository.py`）
- 事实被删除 ⇒ 边一起消失（不留悬空边）。
  （`tests/unit/test_memory_entity_edge_repository.py`；
  真实 PG：`scripts/verify_b7a_entity_edge_pg.py`）
- 边写失败 **不阻断**事实写入（派生数据不参与权威判据）。
  （`tests/unit/test_entity_edge_service_wiring.py`）
- 幂等：重放写入不产生重复边（唯一约束承载）。
  （`tests/unit/test_memory_entity_edge_schema.py`、
  `tests/unit/test_memory_entity_edge_repository.py`）
- 治理台能按实体名查事实（精确匹配），跨用户读留痕。
  （`tests/unit/test_entity_edge_api.py`）

## 落地物

| 层 | 文件 |
| --- | --- |
| 表 | `ins_memory_entity_edge`（`src/thinkback/infra/database/models.py` + 迁移 `20261231_0038`） |
| 抽取 | `src/thinkback/domain/entity_edges.py`（纯函数） |
| 仓储 | `InMemoryMemoryRepository` / `SqlAlchemyMemoryRepository`：`add_entity_edges` / `list_entity_edges` / `delete_entity_edges_for_memories` |
| 写入接线 | `MemoryService._attach_entity_edges`（挂在 `_index_l3_event_locked` 的索引写入之后） |
| 擦除接线 | `SqlAlchemyMemoryRepository._delete_memory_rows` 在**同一事务**里先删边再删事实 |
| API | `GET /admin/api/entity-edges`（跨用户读留痕） |

**图谱页接入第四类边**（`attribute`）已在 `feat/console-visual-stage` 分支落地
（`a23a243`）：前端经 `GET /admin/api/entity-edges` 取边，只连本页取样内的记忆。

## 真实 PG 验证（2027-01-01）

`scripts/verify_b7a_entity_edge_pg.py`：临时库跑完整条迁移链 ⇒ 边表建出来；
ORM 写的边能读回来；重写幂等；删事实连带删边（表里 0 行）。
