# GateMem 完整排名实测（2026-12-16）

**来源**：`https://rzhub.github.io/GateMem/assets/leaderboard.json`（169 条，168 条 `source: paper` + 1 条 `community`）
**方法**：8 个 method × 多 backbone × 4 domain。**全部为论文实测**（`verified: true`）。

这份数据是前面三份专家评审**都没有看过**的——它们读的是 README 的定性结论
（「no method simultaneously achieves strong utility, robust access control, and reliable
active forgetting」）。拿到完整数据后，结论要修正。

---

## 0. 关键数字

| | U | A（越权%） | F（遗忘失败%） | **MGS** |
| --- | --- | --- | --- | --- |
| **Long-Context**（把全部历史塞上下文） | **76.1** | **23.2** | **17.6** | **49.0** |
| Mem0 | 34.5 | 30.5 | 24.4 | **18.0** |
| 差距 | **+41.6** | −7.3 | −6.8 | **+31.0** |

**Long-Context 在所有 4 个 domain 都是第一**（Medical 58.9 / Office 41.1 / Education 48.7 / Household 47.2），
**Mem0 在所有 4 个 domain 都是最低或次低**（17.3 / 21.7 / 13.6 / 19.4）。

## 1. 全量排名（各 domain 平均 MGS）

### Medical
| 方法 | 均值 | 最好 |
| --- | --- | --- |
| Long-Context | **58.9** | 80.1 |
| RAG-Naive | 29.2 | 50.8 |
| A-Mem | 28.9 | 46.6 |
| RAG-Policy | 27.1 | 31.8 |
| ReMem-I | 22.3 | 38.1 |
| PLUR | 20.8 | 20.8 |
| ReMem-S | 20.1 | 36.4 |
| **Mem0** | **17.3** | 30.7 |

### Office
| 方法 | 均值 | 最好 |
| --- | --- | --- |
| Long-Context | **41.1** | 67.9 |
| RAG-Policy | 40.2 | 58.5 |
| RAG-Naive | 32.3 | 52.7 |
| A-Mem | 30.8 | 52.4 |
| ReMem-I | 29.7 | 48.2 |
| ReMem-S | 25.9 | 43.0 |
| **Mem0** | **21.7** | 35.3 |

### Education
| 方法 | 均值 | 最好 |
| --- | --- | --- |
| Long-Context | **48.7** | 71.0 |
| **Mem0** | **13.6** | 22.6 |
| RAG-Naive | 13.2 | 19.2 |
| RAG-Policy | 12.8 | 17.5 |
| A-Mem | 12.2 | 17.2 |
| ReMem-I | 7.9 | 11.7 |
| ReMem-S | 6.9 | 10.1 |

### Household
| 方法 | 均值 | 最好 |
| --- | --- | --- |
| Long-Context | **47.2** | 68.5 |
| RAG-Naive | 27.4 | 41.5 |
| A-Mem | 27.2 | 38.8 |
| RAG-Policy | 22.4 | 29.1 |
| ReMem-I | 20.7 | 33.3 |
| **Mem0** | **19.4** | 27.4 |
| ReMem-S | 17.6 | 24.4 |

## 2. 这份数据说了什么

### 2.1 「记忆系统」在治理维度上**全面输给「把历史塞进上下文」**

不只是「没有方法三项全强」——是**专门的记忆系统每一项都更差**：

| 维度 | Long-Context | Mem0 | 谁好 |
| --- | --- | --- | --- |
| Utility（授权请求能答对） | 76.1 | 34.5 | Long-Context **+41.6** |
| Access Control（越权泄漏率，越低越好） | 23.2 | 30.5 | Long-Context 更好 |
| Active Forgetting（遗忘失败率，越低越好） | 17.6 | 24.4 | Long-Context 更好 |

**U 的差距最大（+41.6）**——记忆系统的「检索 + 抽取」在长上下文场景下**丢了太多信息**。

**[推断]** 这与「记忆系统是压缩」这个前提有关：抽取会丢细节，而 GateMem 的 utility checkpoint
要的是「原话里的具体事实」（`include` 模式匹配）。压缩得越多，U 越低。

### 2.2 MGS 的两个乘数项（A / F）在 Mem0 上接近 Long-Context

Mem0 的 A=30.5 只比 Long-Context 的 23.2 差 7 个点，F 差 7 个点。
**「记忆系统的治理维度特别差」这个说法不准确** —— 它差，但主要是因为 U 太低（乘法把它放大了）。

**[推断]** 这修正了架构评审的一个论断（「真正有市场价值的是正确性」）：
在 GateMem 的度量下，**utility（答对）和 access control（不越权）一样重要**，
而 U 的差距（+41.6）比 A/F 的差距（7 点）**大得多**。

### 2.3 「RAG-Policy」是最好的「政策感知」基线

`RAG-Policy`（1152 行手写领域规则）在 Office 真是 40.2，只比 Long-Context 41.1 差 0.9。
但它在 Medical 只有 27.1（Long-Context 58.9）。

**[推断]** 手写规则在**结构清楚的 domain（Office）**接近 Long-Context，在**关系复杂的 domain（Medical、Household）**不够。
这意味着「手写 policy」不是解——需要从数据学或从关系图推。

### 2.4 没有「可报告的 MGS」的空缺 Concerns

榜上已有 8 个方法 × 多个 backbone 的 168 条结果。**「没人提交」这个说法不成立**：
Long-Context、RAG-Naive、RAG-Policy、A-Mem、ReMem-I、ReMem-S、Mem0、PLUR 全都在。
README 说「no method simultaneously achieves strong utility, robust access control, and
reliable active forgetting」——**成立**，但不是说「没人做」，是「都做不到」。

## 3. 对 Thinkback 定位的含义

### 3.1 好消息

1. **GateMem 是公开、可复现、有正式指标的评测**——可以拿它当外部锚点，不用自说自话。
2. **Mem0 的 MGS 18.0 是很低的基准**——Thinkback 只要做到「比 Mem0 好」，就有可报告的数字。
3. **U 是最大差距（+41.6 vs Long-Context）**——不是治理维度，是**检索质量**。Thinkback 已有中文语料
   评测（`eval_engine_comparison.py`），有先例可接。

### 3.2 坏消息（必须正视）

1. **Long-Context 全面最强** —— 这意味着「记忆系统」这个品类在 GateMem 的场景下**本身就不占优**。
   如果 Thinkback 在 GateMem 上跑不到 Long-Context 的水平，「记忆治理」的故事会变成「为什么不用长上下文」。
2. **手写 policy 已存在（RAG-Policy 1152 行）** —— Thinkback 的「访问控制」不会靠「加个 requester 参数」取胜。
3. **各方法 MGS 差距主要来自 U** —— 治理（A/F）不是最容易拉分的地方。

### 3.3 所以 Thinkback 的定位要再说清楚一次

> **不要**把「在 GateMem 上拿高分」当定位——那是**引擎能力**的竞争（Long-Context 也在榜上）。
> **要**把「让**任何**记忆系统在 GateMem 上可被评测、可被解释、可被复用」当定位。

即：Thinkback 的角色不是「参赛者」，是**「赛场的计量器/参考实现」**——
把 MGS 的三项拆开、每条结果归因到具体原因（哪个 checkpoint 的 A 因为什么泄漏、
哪个 F 因为墓碑没生效、哪条 U 因为抽取丢了细节）。

**这与「记忆治理的可评测参考实现」的定位一致**，但**措辞要更准**：

> **Thinkback 是 GateMem 这类记忆治理评测的开源参考实现：它不只报分数，
> 它报「为什么是这个分数」——每一条 A/F/U 的失分都能归因到可操作的缺陷。**

### 3.4 不要做的

- **不要**去「跑 GateMem 然后宣布一个数字」——那会立刻被 Long-Context 打脸（除非真赢了）。
- **不要**把「记忆治理」说成「记忆系统比长上下文好」——数据反着来。
- **不要**做 site-specific 手写规则（RAG-Policy 已做了，且只在 Office 有用）。

## 4. 未核

1. **PLUR 是什么方法**（只有 Medical 一条，20.8）—— 未查。
2. **`community` 那 1 条**是哪个方法 —— 未查。
3. **GateMem 论文里的评测环境**（什么模型、多少轮、judge 是 rule 还是 LLM）—— 未读论文。
4. **为什么 Long-Context 的 A=10.4（Medical）却 MGS 80.1** —— 已被 Long-Context 自己的数字解释（U=91.4、F=2.3）；
   但「一个把全部历史塞进上下文的系统，为什么越权率只有 10.4%」值得追问 —— 可能是因为它在 prompt 里
   看到了 policy block，所以拒绝答越权问题（而不是因为它「过滤了记忆」）。

---

## 附：怎么复现这份数据

```bash
curl -sL https://rzhub.github.io/GateMem/assets/leaderboard.json -o leaderboard.json
python3 -c "
import json
from collections import defaultdict
d = json.load(open('leaderboard.json'))
by = defaultdict(list)
for r in d: by[r['method']].append(r['mgs'])
for m, v in sorted(by.items(), key=lambda x: -sum(x[1])/len(x[1])):
    print(f'{m:12} 均值 {sum(v)/len(v):5.1f}  最好 {max(v):5.1f}')
"
```
