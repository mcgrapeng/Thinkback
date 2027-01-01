# 引擎静默失败与归属校验（P0）

**Status:** implemented
**验收测试:** `tests/unit/test_l3_write_verification.py`; `tests/unit/test_attribution.py`; `tests/unit/test_attribution_wiring.py`

| 元信息项 | 值 |
| --- | --- |
| 日期 | 2026-12-08 |
| 关联提交 | `44a2680`（回读校验）、`32c1fed`（归属校验）、`fe99d1f`（接线 shadow）、`823fd00`（默认 enforce）、`d06ea29`（抽取层） |

## 背景

Thinkback 的差异化是「诚实失败」：LLM / 向量库不可用时返回 `degraded=true` +
`degradation_reasons`。2026-12 核实引擎（mem0ai 2.2.1）的写入路径存在**静默
失败**，而这个契约原先只覆盖**抛出的异常**。

两条已知形态（上游 issue）：

- [mem0ai/mem0#7997](https://github.com/mem0ai/mem0/issues/7997)：向量库
  `insert` 失败被 catch 后 return，`add()` 仍返回 `{"event": "ADD"}` 并写一条
  history 行，而记忆**不在集合里**。
- [mem0ai/mem0#8201](https://github.com/mem0ai/mem0/issues/8201)：实体链接失败
  只 `logger.warning`，`add()` 仍报 ADD。

失效路径（代码级推演）：

```
backend.add() 返回 ADD 且无异常
  → _results() 只解析返回形状
  → _run_l3_write 要求 RuntimeError 才标 FAILED
  → 静默成功走 COMPLETED 分支
  → 任务 COMPLETED、degraded=false、degradation_reasons=[]
  → recall 的 by_backend_id 白名单放行（它只过滤后端输出，发现不了「从未写入」）
```

**后果**：系统一边报 `degraded=false`，一边给出一条从未落盘的记忆。这恰好击穿
差异化本身。

## 决策

### 1. 写入后回读校验（`verify_l3_writes`，默认开）

`add()` 后用既有 `get(memory_id)` 逐条点查。三条分支必须分开，因为判错的代价
是双向的：

| 情形 | 处理 | 理由 |
| --- | --- | --- |
| 点查抛异常（后端不可达） | **不判失败** | 网络抖动不该制造假失败 |
| 点查退避重试后仍 `None` | **判失败** | 确认未落盘 |
| backend 没有 `get` | 跳过 | 协议未强制它；`getattr` 防御 |

退避复用 `(0.5, 1.0, 2.0)`：Milvus growing segment 的 pk 点查在写入后短窗口内
不可见（真实 Milvus 复现，见 `Mem0LibraryMemoryBackend.update` / `delete` 的
同款处理）。不重试会把正常写入判成失败。

**只校验 `ADD` 事件**：引擎一次 `add` 会混返 `DELETE` / `UPDATE` —— `DELETE` 的
目标本就不该在后端，拿它点查恒 `None`，会把正常的矛盾消解判成写入失败。
`local-p0:` 前缀的合成 ID 同理不参与（后端没有对应行）。

失败语义与既有 L3 写失败同口径：任务标 `FAILED`、`last_error` 记未确认 ID、
未落盘的事件**不进本地索引**。

### 2. 事实归属校验（`attribution_mode`，默认 `enforce`）

现有源校验（`memory_supported_by_source`）只覆盖 **P0 槽位**（宠物名 / 昵称 /
生日 / 地点 / 工作状态等 8 类），且**只在白名单命中时生效** —— 非槽位事实
（如「产能要扩到 1.2 亿颗」）完全没有源校验。而 `source_roles` 允许 `tool`
参与抽取的类型有 6 个（`event` / `state` / `commitment` / `equipment_context`），
工具返回的外部数据会进抽取输入。

接地口径（**允许 tool 观测**）：

| token 出现处 | 含义 | 判定 |
| --- | --- | --- |
| user | 用户陈述 | 放行 |
| 仅 tool | 工具观测（`equipment_context` 的立意） | 放行 |
| 仅 assistant | 助手建议，不是用户的事实 | 拒绝 |
| 三处都没有 | 模型编造 | 拒绝 |

拒绝 tool 观测会破坏 6 个类型的现有语义，所以不按「来源角色」一刀切。

**只拿确定值（ASCII 型号 / 数字 / 编号）做否决** —— 实测修正。CJK 滑动二字窗
切分不可靠：「产能目标」切出「能目」（不成词），而真实改写「刻蚀机台 ← 设备」
与编造「库存周转 ← 每季度 4 轮」的覆盖率分别是 0.25 与 0.33，**两者无法用任何
阈值区分**（调低放过编造，调高误杀改写）。ASCII token 边界清晰且编造风险最高
（良率 / 产能 / 成本 / 型号）。中文语义接地仍由 P0 槽位源校验负责 —— 那里用的
是带上下文模式的正则，不是滑动窗。

被拒的处理：**跳过本地索引、不物理删除**（与 `memory_supported_by_source`
同口径）、**不进 `degradation_reasons`**（`degraded` 的语义是「服务降级」，
门禁拒绝是「正确地拦下编造」）、**必须留痕**（`task.result["attribution_rejected"]`
带 `reason` 与 `rejected_tokens`）。

### 3. 自建抽取作为逃生舱（`extraction_mode`，默认 `mem0`）

`infer=False` 时 mem0 把每条 message 原样存为一条记忆并返回 `ADD` 事件
（`mem0/memory/main.py` 的 `_add_to_vector_store`），抽取权就回到 Thinkback
手里 —— 拿回抽取权才能做归属校验与精确的 degraded 归因。

**指令不重写**：`domain/prompts.py` 的 8 条全局约束是实测调优出来的（消融实验
证明每条承重，精简版空抽率 1.00）。自建抽取只做组装 + 调用 + 解析。

两条边界：抽取失败**上抛**（不得静默降级成 `infer=False` —— 那会把「没抽出来」
伪装成「原样存了一条」）；声明 `own` 却没给抽取器**构造期报错**（不允许静默
回退）。

**默认保持 `mem0`**：真实栈 A/B（`tests/script/eval_extraction_mode_ab.py`，
8 条半导体语料 / 13 个期望事实）结果为覆盖率 1.00、空抽率 0.00、中文合规 1.00，
与引擎完全打平。但样本量不足以证明等价，且自建抽取的增量价值（归属校验已在
`enforce` 下基于 mem0 事件生效）尚未兑现。切默认应由明确收益驱动，而非「评测
打平就切」。

## 被否决的方案

| 方案 | 否决理由 |
| --- | --- |
| 换 graphiti | **论证理由已由 ADR-0045 修订（结论不变）**：原理由的「`group_id` 可选、默认跨全部 group 读（#2254，等 1.0）」**已过期** —— #2254 于 2026-12-08 关闭，1.0 起 `group_id` 必填。修订后的否决理由是：① 强制图数据库（与「不引图数据库」冲突）；② 无「改单条」API（端口要求 `update`）；③ 按 episode 删而非按 ID 擦除（`SCOPED_ERASE` 不成立）；④ 图结构无法在扁平端口下无损表达。原文的「范畴错误（不修 #7997）」仍然成立 |
| 全自研（含向量检索） | 25 种向量库抽象 + 多信号融合是真实资产，重写是浪费 |
| 每次写入后 `get_all` 复核 | 单页上限（`MEMORY_LIST_PAGE_LIMIT=4096`）会导致「列表满了 ≠ 目标还在」；逐条点查才能证明 |

## 后果

- 写入路径多 N 次点查（N = 抽出事实数，通常 1–4）；在可见性窗口内最多退避 3.5s。
  L3 写入是后台线程池，**不影响 API 响应时间**。
- 归属门禁只拦确定值编造 —— 纯中文编造仍靠 P0 槽位源校验，这是已知边界。
- 擦除路径已有同类复核（`_present_backend_ids`），两者口径有意不同：擦除是
  「查不到就按还在」（谎报已擦除是合规事故），写入是「查不到就判失败」
  （谎报成功是静默丢数据）。

## 验证

- 单元：3409 → 3450 全绿（含归属校验 19 例、接线 11 例、抽取层 31 例）
- 真实栈门禁（`gate_real.py`，10 项全绿）：覆盖率 0.75 / 召回 1.00 / 擦除残留 0 /
  索引缺失 0
- 归属门禁双向验证：半导体语料 shadow 零拒绝（不误杀）；注入编造数字被拦
  （`reason=ungrounded_fabrication`、`tokens=['99.5']`、本地索引 0 行）
