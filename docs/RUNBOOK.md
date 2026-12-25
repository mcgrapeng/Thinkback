# Operations Runbook

This runbook helps operators debug and recover Thinkback in production.

## Quick reference

| Symptom | First check | Action |
| --- | --- | --- |
| API returns 500 | `/health/ready`, logs | Check DB / Milvus connectivity |
| API returns 503 | Queue depth | L3 backlog full; adjust workers |
| API returns 429 | `X-RateLimit-*` headers | Adjust plan / rate limits |
| Recall degraded | `degradation_reasons` in response | LLM/embedding/vector store down |
| Task stuck in `running` | Task state machine | Reclaim orphan tasks |
| Memory missing | `memory_status` in DB | Check `DELETED` / `SUPPRESSED` |

## L3 queue overflow

**Symptom**: `POST /v2/memory/events` returns 503.

**Fix**:
1. Increase `MEMORY_L3_EXECUTOR_WORKERS` (default 16)
2. Increase `MEMORY_L3_MAX_PENDING_TASKS` (default 256)
3. Or switch to `MEMORY_L3_WRITE_MODE=sync` for debugging

## Orphan tasks

**Symptom**: Tasks stuck in `running` state forever.

**Cause**: Process crashed mid-task.

**Fix**:
```bash
curl -X POST http://localhost:8000/admin/api/maintenance/reclaim-orphan-tasks
```

Or use admin UI: Overview → 回收孤儿 button.

## LLM / embedding down

**Symptom**: Recall responses marked `degraded=True`.

**Check**:
```bash
curl $MEMORY_LLM_BASE_URL/v1/chat/completions \
  -H "Authorization: Bearer $MEMORY_LLM_KEY"
```

**Fix**:
1. Verify `MEMORY_LLM_BASE_URL` and `MEMORY_LLM_KEY`
2. If using Ollama / vLLM, verify the server is running
3. Switch to `MEMORY_L3_WRITE_MODE=sync` as fallback

## Milvus unreachable

**Symptom**: Append fails, logs show Milvus errors.

**Check**: Milvus 2.6 把 `/healthz` 挂在 **metrics 端口（容器 9091）** 上，
proxy 端口（容器 19530）上**没有**这个路径 —— 拿 proxy 端口探会得到 404，
看起来像「Milvus 挂了」，其实只是探错了地方。

- 本机基建（`MILVUS_URL` 指向 proxy）：`curl http://127.0.0.1:9092/healthz`
  （9092 是宿主映射到容器 9091 的端口）
- 仓库自带的单机实例：`MILVUS_METRICS_HOST_PORT` 默认 9095，
  即 `curl http://localhost:9095/healthz`

真正要确认「能不能用」而不是「活着没有」，用 gRPC 侧的
`pymilvus.MilvusClient(...).list_collections()` —— `/healthz` 只说明进程起来了。

## Milvus collection rebuild (中文 BM25)

**Symptom**: 日志出现 `milvus collection schema drifted from thinkback`，
或者中文查询的 BM25 分数恒为 0。

**Why**: Milvus 不允许原地改 `text` 字段的分析器（`analyzer_params does not
allow update`），而 mem0 自建的集合没有 analyzer_params，中文整句被当成一个词。
换分析器只能新建集合再把行搬过去（ADR-0007）。

**Steps**（新集合名自己定，旧集合保留至少 30 天）：

```bash
# 1. 体检：看两个集合的行数与分析器
uv run python scripts/migrate_milvus_collection.py status \
  --source agent_semantic_memory_v1 --target agent_semantic_memory_v2

# 2. 建好新集合（带中文分析器）并复制式回填，可重复执行
uv run python scripts/migrate_milvus_collection.py backfill \
  --source agent_semantic_memory_v1 --target agent_semantic_memory_v2

# 3. 切换判据：行数一致 + 抽样召回有命中
uv run python scripts/migrate_milvus_collection.py verify \
  --source agent_semantic_memory_v1 --target agent_semantic_memory_v2
```

**Switch**（判据通过后改配置并重启）：

```
MEMORY_MILVUS_COLLECTION=agent_semantic_memory_v2
MEMORY_MILVUS_MIRROR_COLLECTION=agent_semantic_memory_v1
```

镜像集合开着时写入、删除、修改都会同步到旧集合，召回先读新集合、命中不足
时回落旧集合。

**Rollback**（48 小时双读窗口内）：把两个值换回去并重启，不用补数据。

**Cleanup**（窗口结束后）：清空 `MEMORY_MILVUS_MIRROR_COLLECTION`，确认旧集合
不再被写入后再删除；旧集合至少保留 30 天。

## 用例基线门禁（pytest baseline）

`tests/eval/pytest_baseline.json` 钉住「哪些用例必须真的跑起来」。删用例、
把用例 skip 掉，都要显式更新它 —— 门禁因此不会静默失效。

**Symptom**：CI 的 `pytest (no real deps)` 或 `admin console` 红，报
「基线里的 N 条用例没有真的跑起来」。

**先分清是哪一种**：

| 报告里的原因 | 含义 | 修法 |
| --- | --- | --- |
| `被 skip/xfail` | 用例还在，但这次没跑 | 看它为什么 skip |
| `用例不在了` | 用例被删了或改名了 | 确认不再需要保护，跑 `--update` |

### 基线必须按 CI 的环境生成

**这是最常见的一种「本地绿、CI 红」。** CI 上没有 `/tmp` 下的 checkout、
没有全局 skill 库、没有上游源码；开发机有。一条只在开发机上跑得起来的用例
被钉进基线，换到 CI 上就 skip —— 门禁立刻红，而本地那台机器一直是绿的。

`tests/eval/check_pytest_baseline.py` 里的 `ENV_DEPENDENT_TESTS` 把这类用例
显式登记下来：

- **校验路径**会拒绝钉了它们的基线，并说明原因；
- **`--update` 路径**会自动把它们剔除，并点名报告。

新增一条环境依赖型用例时，同步登记进这个清单。登记标准是**实测**的：
把前置条件移走再跑一次，确认它真的 `skip`（而不是 `pass`）。

### 重新生成基线

在一台**没有**那些前置条件的机器上跑（CI runner 就是这种机器）：

```bash
# 用例基线
uv run --group dev python tests/eval/check_pytest_baseline.py \
  --suite tests/unit --update --junit junit.xml

# e2e 基线（浏览器用例）
uv run --group dev python tests/eval/check_pytest_baseline.py \
  --suite tests/e2e --update --junit junit-e2e.xml
```

CI 里有一道 `Baseline is reproducible on a bare runner` 的步骤：在干净的
runner 上重新生成一遍基线，跟入库的那份比对 —— 入库的基线必须是「一台什么
都没有的机器」也能生成出来的那一份。

### 本机想模拟 CI 的干净环境

```bash
mv /tmp/gatemem /tmp/gatemem_hidden   # 需要 /tmp 下 checkout 的用例会 skip
mv ~/.agents/skills ~/.agents/skills_hidden
uv run --group dev python tests/eval/check_pytest_baseline.py \
  --suite tests/unit --update --junit junit.xml
mv /tmp/gatemem_hidden /tmp/gatemem
mv ~/.agents/skills_hidden ~/.agents/skills
```

## 真实栈门禁（gate-real）

真实栈门禁验的是「真实引擎 + 真实向量库」上的抽取质量、召回水位、擦除残留与
混合检索，自包含评测（`make eval`）全绿只证明 fake 编排契约。

**前置**：真实 Milvus、真实 LLM/embedding endpoint、可写的 PostgreSQL。

```bash
docker compose -f deploy/milvus-local/docker-compose.yml up -d
MILVUS_URL=http://localhost:19540 make gate-real
```

宿主访问 Milvus 走 compose 发布的端口（`MILVUS_HOST_PORT`，默认 19540 →
容器 19530）；`.env` 里的 `MILVUS_URL` 要写宿主端口，写成容器端口会连不上，
服务会静默降级（向量库不可达，记忆写不进去）。

**门禁项与地板**：抽取非空率 1.00；期望事实覆盖率 / 召回率 ≥ 0.66；禁存词泄漏 0；
擦除残留 0 条（Milvus / mem0 history / mem0 messages / PG 索引）；幂等重放完全一致；
集合 schema 归 Thinkback（分析器 `chinese`）；英文词与中文词各抽样一次必须命中；
引擎里的每条事实都要有对应的本地 ACTIVE 索引行。

> 这份清单的**权威副本**是 `tests/eval/gate_real_checks.json`；上面这段是人读的
> 版本，改了记得同步。

### 门禁的检查契约

门禁少一项检查、或者地板被调低，**都不会让门禁变红** —— 它照样全绿，只是
守护的东西变少了。而真实栈门禁平时只在 nightly / 手动触发时跑，所以「它一直
绿」几乎不能说明「它还在检查该检查的东西」。

`tests/eval/check_gate_contract.py` 用静态分析（AST 读 `gate_real.py` 里的
`record()` 调用）把实现与入库契约逐项比对：

```bash
make gate-contract        # 进 make check 与每个 PR 的阻断路径
```

会拦下三类漂移：

| 漂移 | 后果 |
| --- | --- |
| 少了一项检查 | 门禁不再守护那件事 |
| 多了未登记的检查 | 新检查没写进契约，地板无人把关 |
| 地板被调低 | 门禁放水（地板**只许升不许降**） |

要改门禁行为，就改 `tests/eval/gate_real_checks.json` 并说明理由 —— 别只改脚本。

核对一份已经跑出来的报告：

```bash
uv run --group dev python tests/eval/check_gate_contract.py \
  --check-gate docs/memory/report/real/gate-<commit>-<时间戳>.json
```

**报告**：`docs/memory/report/real/gate-<commit>-<时间戳>.json`，带 commit 号。
退出码 0 = 全绿。

**自清理**：门禁用自己的作用域（`gate-<hash>`），跑完擦除，两个集合的行数回到
跑前的值 —— 跑完看行数对不上，说明有东西没擦干净。

> **数行数用 `query()`，不要用 `get_collection_stats()` 的 `row_count`。**
> `row_count` 是陈旧/近似值：实测 eval 集合报 112 而实际只有 46 行、v2 报 110
> 而实际 104。拿它判断「跑完行数回到跑前」会误以为没清干净。

**残留检查按作用域查**：门禁的残留检查查的是整个 `gate-` 作用域，不是本次
运行的那一个 `user_id`。差别很实在 —— 按本次 marker 查只能证明「本次跑完
自己那份是干净的」，而早先某次运行留下的原文会一直躺在那儿，门禁照样绿。
实际踩到过：2026-11-04 的一次运行在 `.mem0/history.db` 里留下 8 行明文，
到 2026-12-20 才被一次全存储扫描发现，中间 7 周里门禁每次都绿。

现在这几处都按作用域查：

| 位置 | 查法 |
| --- | --- |
| Milvus | `metadata["user_id"] like "gate-%"` |
| 本地索引 | `user_id like 'gate-%'`（DELETED 墓碑行不算残留） |
| Mem0 history | 正文匹配门禁 marker 的**形状**（`GATE` + 8 位十六进制）—— 该表没有用户列 |
| Mem0 messages | `session_scope like '%gate-%'` + 正文匹配 marker 形状 |

一致性检查（引擎行 vs 本地索引行）**故意**仍按本次的 `user_id` 精确匹配 ——
它比的是本次运行的两边，多算历史运行的事实会让孤儿判定变成另一个东西。

**评测集合**：真实栈的评测/探针脚本写独立集合 `agent_semantic_memory_eval`，
不落生产集合。走 HTTP 驱动运行中服务的脚本（如 `real_mem0_quality_regression.py`）
由服务进程的配置决定集合，被驱动的服务要用
`MEMORY_MILVUS_COLLECTION=agent_semantic_memory_eval` 启动。

### 夜间 CI 的阻断路径

真实栈门禁只在夜间（cron 03:00）或手动触发时跑 —— 它要真实凭据和分钟级时间，
不能进 PR 阻断路径。

但「在夜间跑」不等于「在夜间**拦得住**」。这里曾经长期处于一种危险状态：

> 凭据没配 → `available=false` → 后续步骤全被 `if` 掉 → job 报 **success**。

看板上是一盏绿灯，实际什么都没检查。**这比没有门禁更糟** —— 它让人以为
这条链路有人在看着。现在三道闸挡住这种情况：

| 闸 | 位置 | 拦什么 |
| --- | --- | --- |
| 凭据缺失 = 失败 | `Check credentials` | 没凭据就让 job 红，而不是跳过 |
| 汇总依赖它 | `nightly-full.needs` 含 `real-stack-gate` | 门禁红了，夜间汇总跟着红 |
| 自证跑过 | `Prove the gate actually ran` | 没有报告 = 没执行过 = 失败 |

**确实拿不到凭据时**（私有 fork、一次性排障），显式设仓库变量
`ALLOW_SKIP_REAL_STACK_GATE=true` 才退回跳过 —— 而且会留 `::notice::` 说明
本次未执行任何检查。**默认是失败，不是跳过。**

需要的仓库 secrets：`MEMORY_LLM_BASE_URL` / `MEMORY_LLM_KEY` /
`MEMORY_EMBEDDING_BASE_URL` / `MEMORY_EMBEDDING_API_KEY`；
仓库 variables：`MEMORY_LLM_MODEL` / `MEMORY_EMBEDDING_MODEL` /
`MEMORY_EMBEDDING_DIMS`。模型名写错会让抽取全空、门禁以「召回 0 条」的形式红，
而根因是配置 —— 详见下面的「模型名要写对」。

#### 安全契约脚本也在夜间跑

夜间 job 里除了 `gate-real`，还有两个**安全契约**脚本：

| 脚本 | 断言 | 验的是什么 |
| --- | --- | --- |
| `real_mem0_erase_verification.py` | 19 | PG 索引行 / Milvus 向量行 / Mem0 事实历史 / 原始消息四处都要真擦掉；同源兄弟事实一起消失；审计记录不含原文 |
| `real_mem0_admission_verification.py` | 20 | 属主能看到自己的私密记忆、越权者看不到、没带 requester 时 fail-closed、跨 session 越权是 refuse 而不是 no_memory、受限记忆走 L1 也带 `acl_redacted` |

它们是 ADR-0001 / 0024 / 0027（擦除）与 ADR-0022 / 0023（准入）的验收测试，
**此前从未被任何自动化路径执行过** —— ADR 里写着「已实现、验收测试是这个脚本」，
而那份验收证据是手工跑出来的。

`gate-real` 的擦除检查只查「查不到残留」，这两个脚本查的是更细的契约。两者
是互补关系，不是重复。

两个脚本各自用独立的 history db（`.mem0/ci-*-verify-history.db`），别让它们的
写入混进同一个库 —— 混在一起就分不清哪条断言对应哪次运行。

> **注意**：这两个脚本跑完会在评测集合与 PG 里留下少量行（内容是「青鸟计划…
> 代号」这类**合成数据**），每次跑固定几条，不影响垂类评测 —— 评测按
> `user_id=semi-user` 取作用域，与验证脚本的 `adm-verify-*` 作用域互不可见。

#### 抽取模式 A/B 也在夜间跑

`eval_extraction_mode_ab.py` 比的是**抽取权归属**：同一语料、同一指令，只换
「谁来抽」—— mem0 引擎自己抽，还是自建抽取（`extraction_mode="own"`）。

自建抽取已接线但默认关闭。抽取指令是实测调优出来的（8 条约束，消融实验证明
每条承重），但**指令等价 ≠ 执行等价**：自建多一次 LLM 往返，可能静默丢事实。
切默认之前必须量一次。

判据：自建覆盖率 ≥ 地板 `0.66`，且 ≥ 引擎自己的覆盖率。低于引擎就是「自建丢了
东西」，不要切默认。

> 与 `eval_prompt_ab.py` 的区别：那个比**指令变体**（同一引擎换 prompt），
> 这个比**执行者**。两者不能互相替代。

#### 抽取指令 A/B 也在夜间跑

`eval_prompt_ab.py`：同一套后端、同一批半导体语料，只换**抽取指令**。
现行指令 + 瘦身 / 少量示例 / 覆盖率版等候选变体各跑一遍，量覆盖率、空抽率、
中文合规率。

判据：**至少一个变体**覆盖率达到地板 `0.66`（现行指令实测 1.00）。
指令被改坏不会让任何单元测试变红（自包含评测跑的是假后端），所以必须真实栈跑。

#### HTTP 驱动的真实栈门禁（质量回归 / 短压测 / k6 / 故障注入）

这几个脚本驱动的是**运行中的服务**（`THINKBACK_MEMORY_API_URL`），不是进程内
构造的 MemoryService。CI 在 real-stack-gate job 里把服务起在 `127.0.0.1:18080`：

| 脚本 | 验什么 |
| --- | --- |
| `real_mem0_quality_regression.py` | 14 轮写入/冲突纠正 + 12 次召回 + 跨用户隔离 + 删除后不残留 |
| `real_mem0_p0_short_pressure.py` | P0 压测：并发召回 p95 相对门禁、并发写、删后读 |
| `tests/load/smoke.k6.js`（k6） | 4 VU × 30s 冒烟，断言任务终态、非降级、召回命中 |
| `real_mem0_p0_fault_injection.py` | 三个依赖各自注入不可达 → readiness 503/连不上，恢复后回 200 |

起服务的要点（CI 步骤已按此写）：

- **集合**：服务用 `MEMORY_MILVUS_COLLECTION=agent_semantic_memory_eval` 启动 ——
  这三个脚本的数据不该落生产集合。它们由服务进程的配置决定集合，脚本改不动。
- **限流**：`MEMORY_RATE_LIMIT_PER_MINUTE=600000` / `MEMORY_RATE_LIMIT_BURST=10000`
  —— 压测测的是服务容量，不是限流器（同 `make load-smoke` 的注释）。
- **延迟相对门禁**：CI 给 `p0_short_pressure` 显式传 `--recall-ratio-gate 5.0`。
  默认 3.0 按开发机标定（那边顺序召回 p95 被远端 embedding 主导，0.5–1.8s，
  比值只有 0.5–1.2）；GitHub runner 到 embedding 更快，顺序基线只有 ~290ms，
  8 并发读在 2 vCPU 上再加 ~600ms → 实测 3.09 刚好越线（绝对 p95 889ms）。
  5.0 仍拦得住「并发下串行化/锁死」的吹爆（≈1.4s），又不会随机红。
- **history db**：`MEM0_HISTORY_DB_PATH=.mem0/ci-http-gates-history.db` 隔离。
- **k6**：hosted runner 不预装，CI 显式下载固定版本（`v0.57.0`）。
- **故障注入**不需要运行中的服务：脚本自己起 uvicorn 子进程（故障环境 + 恢复环境）。

#### 覆盖率硬门禁（nightly）

`make coverage` 是硬门禁：行覆盖率低于 `COVERAGE_FLOOR`（92）即非零退出。
它在 2026-10-19 曾被降级为「观测水位」（理由：行覆盖率衡量「这行跑过」，
不衡量「结果对不对」）；现在恢复为硬门禁 —— 大块代码悄悄没人跑时，其它
门禁看不出来（变异审计只变异被覆盖到的代码）。

跑在 nightly-full job（`make check` 之后）—— 不进 `make check`：PR 门禁已经
跑过整套单测几遍，nightly 再跑一遍带 `--cov` 的即可。

#### 生产就绪评测（readiness，进 make check）

`make readiness` 跑 `tests/script/run_production_readiness_evaluation.py` —— 一批
PRD 用例（功能覆盖 / 状态机 / 故障注入 / 并发 / 边界 / 安全 / 性能 / 幂等），
用确定性 fakes，秒级，必须 100% 通过。实际条数看脚本注册表（`_build_registry`），
不要写进 CI 步骤名 —— 写进去就会漂，漂了就得再写一条测试去盯它。

它此前不在任何门禁里 —— 两条用例断言着已被 ADR-0008 放宽的旧契约
（「恰好 user→assistant 两条消息」），通过率一直停在 93.9% 没人知道。
现在进 `make check`。

### 镜像冒烟（docker build verify）

「镜像构建成功」不等于「镜像能跑」。打包环节最容易坏的是运行时：

- 依赖裁剪把运行时需要的包裁掉了
- `profiles/` 没进镜像 → namespace 的类型注册表静默回退到默认注册表，
  行业类型直接变成「未注册」
- `PYTHONPATH` 没设 → 模块找不到
- 非 root 用户对 `/tmp/thinkback` 没写权限

这些在构建输出里一个都看不出来。`docker-build-verify` job 因此在构建之后
**真的把容器起起来**，打 `/health` 与 `/health/live`，容器退出时把日志打出来。

镜像启动要连 PG、Milvus、LLM，所以这个 job 挂了 postgres 服务并起 Milvus；
凭据缺失时跳过冒烟（构建仍然验证），并在输出里留 `::notice::` 说明。

> 只打 `/health` 与 `/health/live`：这两个端点不依赖外部系统。`/health/ready`
> 会探测 PG / Milvus，而容器网络与宿主机不同，探不到宿主机服务是预期的。

### k8s 清单校验（阻断路径）

`make k8s-render` 只把清单打印出来就算完事 —— **渲染能过不代表清单合法**，
集群要等到部署那天才拒收。

`validate_k8s_manifests.py` 做三件事：

1. `kubectl kustomize` 能渲染出清单；
2. 每个资源通过 kubeconform 的**严格** schema 校验（k8s 1.31）；
3. thinkback 自有的环境变量名与 `.env.example` 一致。

第 3 条挡的是最难发现的一类缺陷：变量名写错时容器**照常启动**，只是静默用
默认值。曾经就发生过 —— configmap 里写 `MEMORY_BACKEND_MAX_CONCURRENT_CALLS`，
而真实字段是 `MEMORY_BACKEND_MAX_CONCURRENT_WRITES` / `_READS`，限流静默失效。

schema 已经 vendored 在 `k8s/schemas/1.31.0/`（1.4MB），校验**不依赖网络** ——
kubeconform 默认从 GitHub CDN 下载 schema，那条连接经常卡在 `SYN_SENT`，
表现为校验步骤无限期挂住，门禁自己变成负担。

本地跑：

```bash
make k8s-validate
```

需要 `kubeconform`（`brew install kubeconform`）与 `kubectl`。

## 垂类评测（真实模式）

`gate-real` 验的是「记忆系统本身对不对」；垂类评测验的是「换成垂类语料后还对不对」
—— 工艺咨询 / 设备选型 / 良率分析 / 客户支持四类场景的专业词能不能被记住、被召回，
以及垂类机制（namespace 隔离、类型准入、保留期、assistant 不成为事实）。

两种模式：

- **自包含**（`make eval` 的一步）：内存仓储 + 假后端，不联网、确定性、进 CI。
  **只证明编排契约** —— 假后端不跑 LLM 抽取，整轮原文直接当记忆存，
  所以这里的「抽出来了」是假的，抽取与召回质量都不作数。
- **真实**（`--real`）：真实 PG + Milvus + Mem0 + LLM，看真实抽取与语义召回的水位。
  **不进 PR 门禁**（要真实栈 + 分钟级），但**进夜间 CI**（`real-stack-gate` job）。

```bash
uv run --group dev python tests/script/eval/run_semiconductor_evaluation.py --real
uv run --group dev python tests/script/eval/check_baseline.py \
  --report-dir docs/memory/report/semiconductor \
  --baseline tests/eval/baseline_semiconductor_real.json
```

**模型名要写对**：端点上没有的模型名会让抽取**全空**，门禁以「召回 0 条」的
形式红，而根因是配置。`MEMORY_LLM_MODEL` / `MEMORY_EMBEDDING_MODEL` 要与端点
实际提供的模型一致（端点上有哪些模型：`curl -H "Authorization: Bearer $KEY" $BASE/models`）。
产品默认值面向公有云端点，自建端点必须覆盖。

**报告**：`docs/memory/report/semiconductor/semi-eval-<时间戳>-<run_id>.json`。
真实模式的失败按原因分桶：抽取空 / 抽出来但缺事实 / 事实已在索引却没召回 /
禁词泄漏 / 机制违规。**泄漏与机制违规卡 0** —— 那是正确性问题，不是质量问题。

## Retention cleanup (保留期物理清理)

**What it does**: 到期的事实先不可达（引擎隐藏 + 本地过滤），过了 7 天宽限期
才由这个作业物理删除：向量、引擎侧事实历史、治理行一起删。原始消息不清 ——
消息属于轮次，同轮次可能还挂着没过期的事实。

**Run**:

```bash
# 先看清楚要删哪些，不动数据
uv run python scripts/run_retention_cleanup.py --dry-run

# 真删（作业默认关闭，要 MEMORY_RETENTION_ENABLED=true 或 --force）
uv run python scripts/run_retention_cleanup.py --namespace thinkback --user-id u-123
```

**Scope**: 共享库里跑作业时务必带 `--namespace` / `--user-id`，否则一次运行会
清掉别人的到期数据。

**Audit**: 动作名 `memory.retention.purge`，只留计数。抑制（decay 置
SUPERSEDED）与删除在审计上是两件事，看动作名就能分开。

## Database migration issues

**Symptom**: Alembic migration fails on startup.

**Fix**:
```bash
uv run alembic upgrade head
uv run alembic current
uv run alembic downgrade <revision>
```

## Memory stuck as DELETED

**Symptom**: Memory shows as deleted but shouldn't be.

**Fix**:
1. Check audit log: `GET /admin/api/audit?action=delete`
2. Use governance action to rebuild from journal

## Recovery: rebuild from journal

```bash
curl -X POST http://localhost:8000/admin/api/rebuild \
  -H "Content-Type: application/json" \
  -d '{
    "user_id": "alice",
    "session_id": "support-001",
    "rebuild_l2": true,
    "rebuild_l3": true
  }'
```

## Performance tuning

| Knob | Default | When to adjust |
| --- | --- | --- |
| `MEMORY_L3_EXECUTOR_WORKERS` | 16 | High write throughput |
| `MEMORY_L3_MAX_PENDING_TASKS` | 256 | Burst traffic |
| `MEMORY_L2_LLM_ENABLED` | `true` | Disable to save LLM cost |
| `MEMORY_DECAY_ENABLED` | `false` | Enable for long-tail suppression |

## Contact

For production issues, open an [issue](../.github/ISSUE_TEMPLATE/bug_report.md).
