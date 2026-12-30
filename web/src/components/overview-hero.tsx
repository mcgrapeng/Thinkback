/** 总览 hero：单一 96px 数字作为「今天的头条事实」+ 24h sparkline 趋势。
 *
 * 视觉层（全部基于本项目 token，不写死色值）：
 *   - AuroraBackdrop：WebGL MeshGradient 极光底（懒加载，无 WebGL2 时零开销退回纯色）
 *   - 仪表格栅（.hero-grid）：48px 细线网格 + 径向蒙版，给极光一个「量测面」
 *   - 细颗粒 + 压暗层：文字区压到近黑（正文过 AA），右侧留亮
 *   - SpotlightCard：指针在卡面移动时，卡内缘亮起一圈品牌色光环
 *   - BorderBeam：沿卡片外沿慢速绕行的光带（品牌色，7s 一圈）
 *   - Odometer：大数字按位翻牌（8,247 → 8,251 只有末位滚）
 * reduced-motion：极光 speed=0 静止，光带/描线/翻牌由全局兜底压成终态。
 *
 * 布局：md 以上左右两舱 —— 左舱（主数字 + 结论句）、右舱（趋势读数 + 刷新节奏），
 * 中间一条 1px 竖线隔开。窄屏退回单列纵向。
 */

import { useTranslation } from "react-i18next";
import { ArrowDown, ArrowUp } from "lucide-react";
import { BorderBeam } from "@appica/ui-react/border-beam";
import { GradientGlow } from "@appica/ui-react/gradient-glow";
import { AuroraBackdrop } from "@/components/aurora-backdrop";
import { Odometer } from "@/components/odometer";
import { RefreshCountdown } from "@/components/refresh-countdown";
import { Sparkline } from "@/components/sparkline";
import { SpotlightCard } from "@/components/spotlight-card";
import { StaleIndicator } from "@/components/stale-indicator";
import { deltaTone, deltaToneClass } from "@/lib/delta-tone";
import { cn } from "@/lib/utils";

export function OverviewHero({
  activeMemories,
  trend,
  activeDelta,
  dataUpdatedAt,
  refetchSeconds,
  normalCount,
  personalCount,
}: {
  activeMemories: number;
  /** 24h 趋势；后端不产出时为 undefined（只有 mock 有）。 */
  trend: number[] | undefined;
  activeDelta: number;
  dataUpdatedAt: number;
  refetchSeconds: number;
  normalCount: number;
  personalCount: number;
}) {
  const { t } = useTranslation();
  const trendDelta = trend && trend.length > 1 ? activeMemories - trend[0]! : null;
  return (
    // 「暗舱」：给 hero 挂上 .dark —— 作用域内的 token 全部切到暗色一套
    // （近黑底 + 亮前景），极光与光带的辉光在暗底上才立得住。
    // 亮色主题里它是纸面上唯一一块仪器舱（强对比锚点），暗色主题里与全站融合。
    <section className="dark pt-2">
      <BorderBeam
        color="var(--brand)"
        length={14}
        thickness={1.5}
        speed={7}
        // 常驻绕边（2026-12-30 放宽，DESIGN.md §6「常驻环境动效」）：
        // 光带是 hero 的主视觉之一，7s 一圈。它是环境动效，不传递假信息：
        // 亮的是品牌描边，不表示任何状态。全设备一致，不靠 hover 点亮。
        className="animate-editorial-fade-up rounded-3xl"
      >
        <GradientGlow
          from="var(--brand)"
          via="var(--info-strong)"
          to="var(--violet-strong)"
          angle={110}
          glow={false}
          border
          borderWidth={1}
          speed={9}
          className="animate-editorial-fade-up rounded-3xl"
        >
          <SpotlightCard className="overflow-hidden rounded-[inherit] border border-border bg-background">
          <div className="relative">
            {/* 极光底：装饰层，读屏与键盘完全不可见。 */}
            <div aria-hidden="true" className="aurora-mask pointer-events-none absolute inset-0">
              <AuroraBackdrop className="absolute inset-0" />
              <div className="aurora-grain absolute inset-0" />
            </div>
            {/* 格栅：48px 细线网格，只在右侧极光区可见（径向蒙版）。
                子层是自上而下的扫光带（常驻环境动效，§6）。 */}
            <div aria-hidden="true" className="hero-grid pointer-events-none absolute inset-0">
              <div className="hero-grid-scan absolute inset-x-0 top-0 h-24" />
            </div>
            {/* 压暗层：左舱是文字区，用近黑底把极光盖住（正文/旁白才过 AA），
                到右舱才让极光露出来。 */}
            <div aria-hidden="true" className="aurora-scrim pointer-events-none absolute inset-0" />
            {/* 顶部一条极细的品牌色亮线，把 hero 的上沿「点亮」。 */}
            <div aria-hidden="true" className="editorial-hairline absolute inset-x-10 top-0 h-px" />

            <div className="relative grid gap-8 p-6 md:grid-cols-[minmax(0,1fr)_252px] md:gap-0 md:p-10">
              {/* ── 左舱：主数字 ─────────────────────────────── */}
              <div className="min-w-0">
                <p className="section-label mb-6">{t("ACTIVE MEMORIES · 实时索引")}</p>
                <div className="flex flex-wrap items-end gap-x-6 gap-y-3">
                  <span className="text-display-xl text-foreground-intense leading-none">
                    <Odometer value={activeMemories} />
                  </span>
                  {activeDelta !== 0 ? (
                    <span
                      className={cn(
                        "mb-2 flex items-center gap-1 text-base font-medium tabular-nums",
                        // 有效记忆变多是好事 → higher-better（旧实现这里染成红色）
                        deltaToneClass(deltaTone(activeDelta, "higher-better")),
                      )}
                      aria-label={
                        activeDelta > 0
                          ? t("增加 {{delta}}", { delta: activeDelta })
                          : t("减少 {{delta}}", { delta: -activeDelta })
                      }
                    >
                      {activeDelta > 0 ? (
                        <ArrowUp aria-hidden="true" className="size-4" />
                      ) : (
                        <ArrowDown aria-hidden="true" className="size-4" />
                      )}
                      {Math.abs(activeDelta)}
                      <span className="text-sm text-foreground-muted">{t("较上次刷新")}</span>
                    </span>
                  ) : null}
                </div>
                <p className="mt-6 max-w-xl text-base text-foreground-muted leading-relaxed">
                  {t(
                    "当前已索引 {{total}} 条有效记忆，覆盖 {{normal}} 条普通记忆与 {{personal}} 条个人偏好。",
                    {
                      total: activeMemories.toLocaleString(),
                      normal: normalCount.toLocaleString(),
                      personal: personalCount.toLocaleString(),
                    },
                  )}
                </p>
              </div>

              {/* ── 右舱：趋势与刷新节奏 ─────────────────────── */}
              <aside className="flex flex-col justify-between gap-5 border-t border-border/60 pt-6 md:border-l md:border-t-0 md:pl-8 md:pt-0">
                {/* 趋势区：真实后端的 overview_stats() 不产出 trends（只有 mock 有）。
                    旧实现在缺趋势时只留一个「过去 24h —」，像坏掉了。改为明说「后端未提供」。 */}
                {trend?.length ? (
                  <div>
                    <Sparkline
                      data={trend}
                      width={252}
                      height={56}
                      fill
                      smooth
                      strokeClass="stroke-foreground-intense"
                      endClass="fill-foreground-intense"
                      ariaLabel={t("过去 24 小时有效记忆数趋势")}
                    />
                    <p className="mt-2 flex items-center justify-between text-xs text-foreground-muted">
                      <span>{t("过去 24h")}</span>
                      <span className="tabular-nums">
                        {t("起 {{value}}", { value: trend[0]!.toLocaleString() })}
                      </span>
                    </p>
                    {trendDelta !== null ? (
                      <p className="mt-1 text-sm text-foreground-emphasis tabular-nums">
                        {t("24h 净增 {{delta}}", {
                          delta: `${trendDelta > 0 ? "+" : ""}${trendDelta.toLocaleString()}`,
                        })}
                      </p>
                    ) : null}
                  </div>
                ) : (
                  <p className="text-sm text-foreground-muted">
                    {t("后端未提供 24h 趋势数据")}
                    <span className="block text-xs text-foreground-soft">
                      {t("下方为当前快照值，30s 刷新一次")}
                    </span>
                  </p>
                )}

                <div className="flex flex-col gap-1 text-sm text-foreground-muted">
                  <span>
                    {t("下次刷新 ·")}{" "}
                    <RefreshCountdown
                      startedAt={dataUpdatedAt || Date.now()}
                      intervalSeconds={refetchSeconds}
                      className="inline"
                    />
                  </span>
                  <StaleIndicator updatedAt={dataUpdatedAt} prefix="上次同步" />
                </div>
              </aside>
            </div>
          </div>
        </SpotlightCard>
        </GradientGlow>
      </BorderBeam>
    </section>
  );
}
