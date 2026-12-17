/** 分布条卡片与四组状态顺序常量。
 *
 * 从 pages/overview.tsx 抽出（原文件 808 行，超出项目 500 行约定）。
 * 行为零改变：列宽用 min-w + flex-wrap（200% 字号下不横向溢出，见
 * distribution-overflow.test.ts）。
 *
 * 中性条用 `bg-neutral` 而不是 `bg-neutral-strong`：`--neutral-strong`（亮色
 * #98a2b3）设计用途是圆点 / 左边框等非文字图形，对轨道 #ebe7df 只有 2.09:1 ——
 * 条在轨道里几乎不可辨。`--neutral`（#364153）对卡面 10.30:1、对轨道 8.36:1。
 * 暗色下 --neutral 是 #99a1af，对轨道 5.64:1，同样达标。
 * `--neutral-strong` token 本身不动（audit 时间轴圆点、govern 卡片左边框仍在用）。
 */

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { cn } from "@/lib/utils";

export const TASK_STATUS_ORDER = [
  { key: "running", label: "运行中", bar: "bg-info" },
  { key: "pending", label: "等待中", bar: "bg-neutral" },
  { key: "completed", label: "已完成", bar: "bg-success" },
  { key: "failed", label: "失败", bar: "bg-error" },
  { key: "dead_letter", label: "死信", bar: "bg-violet" },
] as const;

export const MEMORY_STATUS_ORDER = [
  { key: "ACTIVE", label: "有效", bar: "bg-success" },
  { key: "SUPERSEDED", label: "已取代", bar: "bg-neutral" },
  { key: "DELETED", label: "已删除", bar: "bg-neutral" },
  { key: "SUPPRESSED", label: "已抑制", bar: "bg-neutral" },
] as const;

export const CLASSIFICATION_ORDER = [
  { key: "normal", label: "普通", bar: "bg-success" },
  { key: "personal", label: "个人", bar: "bg-info" },
  { key: "sensitive", label: "敏感", bar: "bg-warning" },
  { key: "restricted", label: "受限", bar: "bg-error" },
] as const;

export const SOURCE_TYPE_ORDER = [
  { key: "chat_round", label: "对话抽取", bar: "bg-info" },
  { key: "manual_fix", label: "人工修正", bar: "bg-warning" },
  { key: "session_rebuild", label: "会话重建", bar: "bg-success" },
  { key: "import", label: "导入", bar: "bg-neutral" },
  { key: "system_migration", label: "系统迁移", bar: "bg-violet" },
] as const;

export function DistributionBars({
  title,
  description,
  rows,
  counts,
  className,
}: {
  title: string;
  description: string;
  rows: readonly { key: string; label: string; bar: string }[];
  counts: Record<string, number>;
  className?: string;
}) {
  const known = rows.reduce((sum, row) => sum + (counts[row.key] ?? 0), 0);
  const unknown = Object.entries(counts).reduce(
    (sum, [k, v]) => (rows.some((r) => r.key === k) ? sum : sum + v),
    0,
  );
  const total = known + unknown;
  const max = Math.max(1, ...rows.map((row) => counts[row.key] ?? 0), unknown);
  return (
    <Card className={className}>
      <CardHeader className="pb-2">
        <div className="flex items-baseline justify-between gap-3">
          <CardTitle className="text-sm">{title}</CardTitle>
          <p className="text-2xl font-semibold tabular-nums text-foreground-intense">
            {total.toLocaleString()}
          </p>
        </div>
        {/* 说明正文升 15px：旧实现 text-xs(12px)，这是完整的一句话而不是
            表格轴标签，12px 在 1x 视口下已低于舒适阅读下限。 */}
        <CardDescription className="text-body">{description}</CardDescription>
      </CardHeader>
      <CardContent>
        <ul className="space-y-2.5">
          {rows.map((row) => {
            const value = counts[row.key] ?? 0;
            const pct = total > 0 ? Math.round((value / total) * 100) : 0;
            return (
              <li key={row.key} className="flex flex-wrap items-center gap-3">
                {/* 行标签是主体信息（15px）；括号里的百分比是辅助，保留 12px。 */}
                <span className="min-w-[6ch] shrink-0 text-body text-foreground-muted">
                  {row.label}
                </span>
                <span
                  aria-hidden="true"
                  className="h-1 min-w-[2rem] flex-1 overflow-hidden rounded-full bg-background-strong"
                >
                  {/* min-w：非零值的条至少 4px 宽。旧实现只写 width%，实测真实数据下
                      18 条里 9 条宽度 < 4px（最极端 0.4px）—— 条形小到看不见，信息实际
                      由右对齐数字承担。0 值仍不渲染（width: 0），不谎报比例。 */}
                  <span
                    className={cn("block h-full rounded-full", row.bar)}
                    style={{ width: `${(value / max) * 100}%`, minWidth: value > 0 ? "4px" : undefined }}
                  />
                </span>
                <span className="min-w-[9ch] text-right font-mono text-xs tabular-nums text-foreground-emphasis">
                  {value} <span className="text-foreground-muted">({pct}%)</span>
                </span>
              </li>
            );
          })}
          {unknown > 0 ? (
            <li className="flex flex-wrap items-center gap-3">
              <span className="min-w-[6ch] shrink-0 text-body text-foreground-muted">其他</span>
              <span
                aria-hidden="true"
                className="h-1 min-w-[2rem] flex-1 overflow-hidden rounded-full bg-background-strong"
              >
                <span
                  className="block h-full rounded-full bg-neutral"
                  style={{ width: `${(unknown / max) * 100}%`, minWidth: unknown > 0 ? "4px" : undefined }}
                />
              </span>
              <span className="min-w-[9ch] text-right font-mono text-xs tabular-nums text-foreground-emphasis">
                {unknown}
              </span>
            </li>
          ) : null}
        </ul>
      </CardContent>
    </Card>
  );
}
