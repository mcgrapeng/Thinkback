/** 热力图:60 格 5×12 网格,每格颜色深浅代表数值大小,悬停 tooltip。
 * 用于总览 5min 吞吐可视化。底部带色带图例 + 时间轴标注。 */

import { useState } from "react";
import { cn } from "@/lib/utils";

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
  const [hover, setHover] = useState<number | null>(null);
  // 后端可能不返回 timeline（真实 metrics.snapshot() 只有 count / per_minute）。
  // 缺字段必须降级到 emptyHint，不能抛错 —— 抛错会被路由级 CatchBoundary 吃掉整个外壳。
  const flat = (data ?? []).slice(0, rows * cols);
  const max = Math.max(1, ...flat);
  if (flat.length === 0) {
    return (
      <div className={cn("text-center text-sm text-foreground-muted", className)}>
        {emptyHint}
      </div>
    );
  }
  return (
    <div className={cn("space-y-1.5", className)}>
      <div
        role="img"
        aria-label={ariaLabel}
        className="grid gap-1"
        style={{ gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))` }}
        onMouseLeave={() => setHover(null)}
      >
        {Array.from({ length: rows * cols }).map((_, i) => {
          const v = flat[i] ?? 0;
          const intensity = v / max;
          return (
            <div
              key={i}
              onMouseEnter={() => setHover(i)}
              className={cn(
                "aspect-square rounded transition-colors",
                // 零值格固定灰底；非零格才吃 cellClassName（回落 bg-info）。
                // 旧实现把 cellClassName 无条件拼在后面，twMerge 判定它胜出，
                // 零值格的灰底被删掉 → 「0 次」与「1 次」同色，数据可视化失效。
                v === 0 ? "bg-background-muted" : (cellClassName ?? "bg-info"),
              )}
              style={
                v > 0
                  ? { opacity: 0.15 + intensity * 0.85 }
                  : undefined
              }
            />
          );
        })}
      </div>
      {/* 图例:色带 + 少→多 + 时间轴 */}
      {showLegend ? (
        <div className="flex items-center gap-2 text-[0.625rem] text-foreground-soft">
          <span>少</span>
          <div className="flex h-2 flex-1 gap-px overflow-hidden rounded-full">
            {[0.15, 0.35, 0.55, 0.75, 1].map((o) => (
              <div
                key={o}
                className={cn("flex-1", cellClassName ?? "bg-info")}
                style={{ opacity: o }}
              />
            ))}
          </div>
          <span>多</span>
          <span className="ml-auto tabular-nums">-5min ← 现在</span>
        </div>
      ) : null}
      {hover !== null && flat[hover] !== undefined ? (
        <p className="text-xs text-foreground-muted tabular-nums">
          第 {hover + 1} 格 · {flat[hover]} 次
        </p>
      ) : null}
    </div>
  );
}
