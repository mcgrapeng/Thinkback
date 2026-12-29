/** 热力图：60 格 5×12 网格，每格颜色深浅代表数值大小，悬停 tooltip。
 * 用于总览 5min 吞吐可视化。底部带色带图例 + 时间轴标注。 */

import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";

/** 非零格的最低不透明度。
 *
 * 旧实现是 `0.15 + intensity * 0.85`。下限 0.15 渲染出的颜色（亮色 info@0.15 =
 * #d9e9f3）与零值格 #f5f2ec 只差 1.11:1 —— 「0 次」与「1 次」分不开。
 *
 * 取 0.40：亮色下对卡面 1.84:1、对零值格 1.65:1；暗色下 2.60 / 2.38，双模式都过
 * 1.5:1。0.35 刚好卡在 1.51，裕度太薄。
 *
 * 图例色带必须从同一个下限起步（LEGEND_STEPS），否则图例与实际编码不符。 */
const INTENSITY_FLOOR = 0.4;

/** 图例色带：下限到 1 等距 5 档。最低档等于 INTENSITY_FLOOR。 */
const LEGEND_STEPS = [0.4, 0.55, 0.7, 0.85, 1] as const;

export function Heatmap({
  data,
  rows = 5,
  cols = 12,
  className,
  ariaLabel,
  cellClassName,
  emptyHint = "过去 5min 无数据",
  showLegend = true,
}: {
  data: number[];
  rows?: number;
  cols?: number;
  className?: string;
  ariaLabel?: string;
  cellClassName?: string;
  emptyHint?: string;
  showLegend?: boolean;
}) {
  const { t } = useTranslation();
  const [hover, setHover] = useState<number | null>(null);
  const summaryId = useId();
  // 后端可能不返回 timeline（真实 metrics.snapshot() 只有 count / per_minute）。
  // 缺字段必须降级到 emptyHint，不能抛错 —— 抛错会被路由级 CatchBoundary 吃掉整个外壳。
  const flat = (data ?? []).slice(0, rows * cols);
  const max = Math.max(1, ...flat);
  if (flat.length === 0) {
    return (
      <div className={cn("text-center text-sm text-foreground-muted", className)}>
        {t(emptyHint)}
      </div>
    );
  }
  // 读屏 / 键盘拿到的数值摘要：旧实现整个热力图是一个 role="img" + 一句 label，
  // 60 格的数值只能靠鼠标 hover（实测 cell 无 tabindex / title / 文本），触屏与键盘
  // 完全拿不到数据。
  const summary = flat
    .map((value, index) => `${index + 1}:${value}`)
    .join(" ");
  return (
    <div className={cn("space-y-1.5", className)}>
      {/* 悬停环是网格上的一个独立覆盖层，而不是加在格子身上：
          格子的 opacity 编码（0.4–1）会把加在它身上的环一起压暗，
          低值格几乎看不见环。环按索引算位置，跟着指针移动。 */}
      <div className="relative" onMouseLeave={() => setHover(null)}>
        <div
          role="img"
          aria-label={ariaLabel}
          // 数值摘要挂在 aria-describedby 上，读屏在报完标签后能读到具体数值。
          aria-describedby={summaryId}
          className="grid gap-1"
          style={{ gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))` }}
        >
        {Array.from({ length: rows * cols }).map((_, i) => {
          const v = flat[i] ?? 0;
          const intensity = v / max;
          return (
            <div
              key={i}
              onMouseEnter={() => setHover(i)}
              // 零值格固定灰底；非零格才吃 cellClassName（回落 bg-info）。
              // 旧实现把 cellClassName 无条件拼在后面，twMerge 判定它胜出，
              // 零值格的灰底被删掉 → 「0 次」与「1 次」同色，数据可视化失效。
              //
              // 只有非零格参与入场错峰（从左到右每格 12ms，封顶 400ms）：
              // 灰底是画布，有数据的格才是「亮起来的部分」。零值格的 style 保持
              // 为空（A6 的断言要求零值格没有任何 inline style）。
              className={cn(
                "aspect-square rounded",
                v > 0 && "cell-in",
                v === 0 ? "bg-background-muted" : (cellClassName ?? "bg-info"),
              )}
              style={
                v > 0
                  ? {
                      opacity: INTENSITY_FLOOR + intensity * (1 - INTENSITY_FLOOR),
                      animationDelay: `${Math.min(i * 12, 400)}ms`,
                    }
                  : undefined
              }
            />
          );
        })}
        </div>
        {hover !== null && flat[hover] !== undefined ? (
          <span
            aria-hidden="true"
            className="pointer-events-none absolute rounded ring-1 ring-foreground-intense transition-[left,top] duration-[var(--duration-fast)] ease-[var(--ease-out)]"
            style={{
              // 第 k 格左缘 = k × (100% + gap) / cols：百分比按容器宽算，
              // 除以列数后与 gap 的补偿一起落在同一个表达式里。
              left: `calc(${hover % cols} * (100% + 4px) / ${cols})`,
              top: `calc(${Math.floor(hover / cols)} * (100% + 4px) / ${rows})`,
              width: `calc((100% - ${(cols - 1) * 4}px) / ${cols})`,
              height: `calc((100% - ${(rows - 1) * 4}px) / ${rows})`,
            }}
          />
        ) : null}
      </div>
      {/* 数值摘要（读屏可读；键 / 触屏拿不到 hover 的数值）。 */}
      <p id={summaryId} className="sr-only">
        {t("每格次数（从旧到新）：{{summary}}", { summary })}
      </p>
      {/* 图例：色带 + 少→多 + 时间轴 */}
      {showLegend ? (
        <div className="flex items-center gap-2 text-xs text-foreground-soft">
          <span>{t("少")}</span>
          <div className="flex h-2 flex-1 gap-px overflow-hidden rounded-full">
            {LEGEND_STEPS.map((o) => (
              <div
                key={o}
                className={cn("flex-1", cellClassName ?? "bg-info")}
                style={{ opacity: o }}
              />
            ))}
          </div>
          <span>{t("多")}</span>
          <span className="ml-auto tabular-nums">{t("-5min ← 现在")}</span>
        </div>
      ) : null}
      {/* 悬停读数：预留固定高度，旧实现是条件渲染 —— 实测 hover 时下方内容被推下 22px
          （布局跳动）。 */}
      <p className="h-4 text-xs text-foreground-muted tabular-nums" aria-hidden="true">
        {hover !== null && flat[hover] !== undefined
          ? t("第 {{index}} 格 · {{count}} 次", { index: hover + 1, count: flat[hover] })
          : ""}
      </p>
    </div>
  );
}
