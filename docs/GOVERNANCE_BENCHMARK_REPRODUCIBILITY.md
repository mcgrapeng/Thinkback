# 治理评测的第三方复核指南

本指南说明**第三方**如何独立复核 Thinkback 的治理评测结果。

复核的不是「Thinkback 说自己有多强」，而是「Thinkback 说的治理属性，
在你自己的机器上是否成立」。

依据：[ADR-0035](adr/0035-governance-benchmark-external-reproducibility.md)。

## 你需要什么

- Python 3.12 或更高版本；
- 这个仓库。

**不需要**数据库、Milvus、mem0、LLM、API key，也不需要 `pip install`
任何东西。评测只用 Python 标准库和仓库自身的核心模块。

（这一点有契约测试守着：`test_the_evaluation_needs_no_third_party_package`
会屏蔽全部第三方包后跑一遍评测，失败就红。）

## 三步

```bash
git clone <repo-url> && cd thinkback

# 1) 跑评测，把规范形态写到临时文件
python3 tests/script/run_self_contained_evaluation.py \
    --output-dir /tmp/tb-reports \
    --canonical-out /tmp/tb-canonical.json

# 2) 与仓库里的参考产物逐字比对
python3 tests/script/run_self_contained_evaluation.py \
    --output-dir /tmp/tb-reports \
    --compare-canonical tests/eval/reference_self_contained_canonical.json

# 3) 看退出码
echo $?
```

**退出码 0** = 与参考逐字一致；**1** = 不一致（stderr 会指出是哪条
用例、参考是什么、实际是什么）；**2** = 输入错误（例如参考文件不存在）。

## 关于「逐字一致」

参考产物是**规范形态**：剥掉了 `run_id`、生成时间、每条用例的耗时，
并把 `detail` 里嵌的时刻替换成 `<timestamp>`。

这些字段让人读的报告可追溯，但会让逐字比对永远失败。实质内容
（20 条用例的通过结果、11 个类别的聚合）一个都没动。

时刻只抹 UTC 形式（`2026-12-29 05:37:00.676928+00:00`）。如果将来有用例
在 `detail` 里写别的形式的不稳定内容，逐字比对会失败 —— 那时该修的是
那个用例，不是放宽规范化规则。

## 你在复核什么

20 条用例，11 个类别：

| 类别 | 条数 | 测什么 |
|---|---|---|
| 主路径 | 2 | 写入 → 召回的基本链路 |
| 冲突解决 | 3 | 新事实取代旧事实 |
| 删除 | 2 | 删后不可召回（含删全部） |
| 召回质量 | 3 | 精确率、top-k、token 预算裁剪 |
| 安全 | 1 | 受限内容不进 L3 |
| 幂等性 | 2 | 重复 round / 重复删除只做一次 |
| 并发安全 | 2 | 锁外写不死锁 |
| 管理面 | 2 | 列表、update 的契约 |
| 跨 session | 1 | L3 跨会话可用 |
| 降级 | 1 | 后端故障时主链路不崩 |
| 隔离 | 1 | 用户 A 召不到用户 B |

用例的完整定义在 `tests/script/run_self_contained_evaluation.py` 里，
直接读即可 —— 这不是黑盒。

## 如果不一致

1. stderr 会点名具体用例，先看那条的 `detail` 差异；
2. 确认你 checkout 的 commit 与参考产物对应的 commit 相同（参考产物在
   `tests/eval/reference_self_contained_canonical.json`，随 commit 一起走）；
3. 如果 commit 相同但结果不同，那**就是行为漂移了** —— 请开 issue，
   附上你的 `git rev-parse HEAD` 与 `/tmp/tb-canonical.json`。

## 这不是什么

- **不是能力基准**。这里不测「记忆能力多强」，不与任何外部基准比。
  能力基准路线见
  [ADR-0034](adr/0034-benchmark-stance-governance-only.md) 的否决记录。
- **不是合规认证**。11 个类别是治理属性，不是任何法规的合规声明。
- **不是真实栈评测**。真实栈评测（依赖 mem0 + Milvus + PG + 真实 LLM）
  天然不可逐字复现 —— LLM 输出有随机性，外部服务有版本漂移。
  本指南只覆盖自包含评测。

## 复现结果

`docs/report/` 下的运行产物不入库（每次运行的时刻与耗时都不同），
仓库里只留**参考产物**这一份基线。
