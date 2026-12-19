# decay 不该抢保留期作业的清理时机

**Status:** implemented
**验收测试:** `tests/unit/test_memory_decay.py`; `tests/unit/test_retention_three_stages_e2e.py`

ADR-0010 把「内容有多旧」与「我们持有它多久没用」分成两件事：

- **TTL / 保留期**：到期先不可达 → 宽限期 → 物理清理；
- **decay**：持有够久且久未被召回 → 抑制（不可达而非删除）。

但两条路径**会撞车**，撞车的后果是数据永久留存。

## 缺陷

保留期作业只查 **ACTIVE** 行：

```sql
-- src/thinkback/memory/repositories/sqlalchemy.py:1145
WHERE expires_at <= :before
  AND memory_status = 'ACTIVE'
```

decay 抑制一条记忆时把它置成 `SUPPRESSED`（`mark_memory_suppressed`）。

⇒ **一条已到期、且「持有很久 + 久未被召回」的记忆，被 decay 抑制后就不再是 ACTIVE，
保留期作业永远看不到它 —— 数据无限期留存，而它的到期日明明已经过了。**

实测（ADR-0016 第 4 步落地时发现）：

```
decay 抑制条数: 1
  status: SUPPRESSED | expires_at: 2026-11-01 00:00:00+00:00

保留期作业: scanned=0 purged=0
引擎侧记录还在? True
```

`scanned=0` —— 作业根本没看到这条记录。明文（引擎侧的向量与 history 行）
永久留在那里。

## 决策

**decay 跳过已到期的行。**

到期记忆的正确定归宿是保留期作业：到期先不可达（decay 抑制也让它不可达，
但 decay 不删数据），宽限期满后物理清理。decay 只管「没到期但长期没用」的
长尾。

理由不只是「职责纯洁」——是**保留期作业是唯一会物理删除数据的那一段**。
decay 抢走它的目标，就等于把「到期后必然被清理」变成「到期后可能永远不被
清理」。

## 代价

- decay 的候选集变小：已到期的记忆不再被抑制，而是等保留期作业。
- 已到期的记忆在宽限期内**状态仍是 ACTIVE**（不可达靠 `memory_is_expired`
  过滤，不是靠状态位）。这是对的 —— 宽限期存在的意义就是「可挽回」。

## 关系

- 与 ADR-0010 互补：本条把 ADR-0010 说的「两件事分开」**落实成代码约束**。
- 与 ADR-0016 §4 相关：引擎侧 TTL 移除后，到期判定完全由本地索引承担，
  这条修的是本地索引与 decay 之间的交互。
