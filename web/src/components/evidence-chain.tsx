/** 证据链光路：从 L3 事实流到来源原文的有向链路（ADR-0039 §8.3）。
 *
 * **为什么是「光路」而不是一列箭头**
 *
 * 这条链要回答的问题是「这条记忆从哪来」。清单式的「L3 ← L1」能回答
 * *是什么*，但读不出**方向** —— 而方向恰恰是溯源的核心（L3 是结论，
 * L1 是依据，箭头必须从结论指向依据）。一条有方向、会流动的光带把这件事
 * 一次说清：光从事实流回原文。
 *
 * **诚实边界：只有两级，不画假的中间层**
 *
 * 规格里写的是「L3 事实 → L2 上下文 → L1 原始轮次」三级。但后端
 * ``/admin/api/memories/{id}/source`` 返回的**只有 L1 轮次**（``rounds``）——
 * L2 是**会话级**的聚合摘要，不按单条记忆反链，它不在这条链上。
 * 画一个假的 L2 中间层就是「看起来有、其实推出来」—— 那正是
 * ADR-0022 反复警告的事。所以这里画**两级**，并在图上说明 L2 的位置。
 *
 * **不引入 GPU**：光路是装饰层，用 CSS 渐变 + 一个 keyframes 足够
 * （DESIGN.md §6 的性能预算：只动 transform / opacity / background-position）。
 *
 * **reduce 终态**：光点静止，但**方向箭头保留** —— 方向是信息，不是装饰，
 * 不能只靠动效传达（DESIGN.md §8.3 的验收口径）。
 */

import { useTranslation } from "react-i18next";

import { cn } from "@/lib/utils";

/** 光路的层级（自上而下）：事实 → 来源轮次。 */
export const EVIDENCE_CHAIN_LEVELS = ["fact", "source"] as const;

export function EvidenceChain({
  sourceCount,
  className,
}: {
  /** 来源轮次数（0 = 没有原文反链）。 */
  sourceCount: number;
  className?: string;
}) {
  const { t } = useTranslation();

  return (
    <div
      className={cn(
        "rounded-xl border border-border-muted bg-background-subtle p-4",
        className,
      )}
      data-testid="evidence-chain"
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <p className="section-label label-latin" aria-hidden="true">
          EVIDENCE
        </p>
        <p className="text-xs text-foreground-muted">
          {t("这条记忆的来源链：{{count}} 个来源回合", { count: sourceCount })}
        </p>
      </div>

      {/* 链路：事实 →（光路）→ 来源轮次。 */}
      <ol className="mt-3 space-y-0" aria-label={t("记忆来源链")}>
        <li className="flex items-center gap-3">
          <span
            aria-hidden="true"
            className="inline-flex size-7 shrink-0 items-center justify-center rounded-full border border-border-emphasis bg-background text-xs font-medium text-foreground-intense"
          >
            L3
          </span>
          <span className="min-w-0 text-body text-foreground-intense">
            {t("这条记忆（抽取出的事实）")}
          </span>
        </li>

        {/* 光路：垂直渐变光带 + 流动光点 + 末端箭头。 */}
        <li className="relative flex justify-start py-1 pl-3.5" aria-hidden="true">
          <span className="evidence-beam relative block h-10 w-px overflow-hidden">
            <span className="evidence-beam-dot absolute left-1/2 top-0 h-1.5 w-1.5 -translate-x-1/2 rounded-full" />
          </span>
          {/* 方向箭头：静止态也在（方向是信息，不是装饰）。
              颜色用 foreground-soft 而不是 border-emphasis：实测暗色下
              border-emphasis 对卡面只有 2.21:1（低于 WCAG 1.4.11 的 3:1），
              foreground-soft 两态都 >4.6:1。 */}

          <svg
            className="absolute bottom-0 left-[calc(0.875rem-0.25rem)] size-2 text-foreground-soft"
            viewBox="0 0 10 10"
            fill="none"
          >
            <path d="M5 1 L9 8 L1 8 Z" fill="currentColor" />
          </svg>
        </li>

        <li className="flex items-center gap-3">
          <span
            aria-hidden="true"
            className="inline-flex size-7 shrink-0 items-center justify-center rounded-full border border-border bg-background text-xs font-medium text-foreground-emphasis"
          >
            L1
          </span>
          <span className="min-w-0 text-body text-foreground-emphasis">
            {t("来源回合（journal 原文）")}
          </span>
        </li>
      </ol>

      {/* L2 的真实位置说明：它是会话级聚合，不在这条单记忆链上。 */}
      <p className="mt-3 text-xs text-foreground-soft">
        {t(
          "L2 摘要是会话级聚合，不按单条记忆反链 —— 它不在这条链上，而是在同一会话的上下文里。",
        )}
      </p>
    </div>
  );
}
