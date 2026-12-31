/** 侧栏导航链接：激活指示条（Motion 共享 layoutId）+ 收起态 tooltip。
 *
 * 从 layout.tsx 抽出（后者已到 500 行约定上限）。图标/标签/aria 语义与旧实现一致：
 * 激活态不改 padding、不叠 hover 底色，只留左边 3px 指示条 + 字重/前景色。
 */

import type { LucideIcon } from "lucide-react";
import { motion } from "motion/react";
import { AppLink } from "@/components/app-link";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { motionTokens } from "@/lib/motion-tokens";
import { cn } from "@/lib/utils";

export type NavTo =
  | "/"
  | "/memories"
  | "/graph"
  | "/tasks"
  | "/govern"
  | "/audit"
  | "/config"
  | "/integration";

export function NavLink({
  to,
  label,
  icon: Icon,
  active,
  collapsed,
  onNavigate,
  scope,
}: {
  // 路由白名单而不是 string：<Link to> 的类型是字面量联合，宽化成 string 会报错。
  // 好处是侧栏里写错路径在编译期就红。
  to: NavTo;
  label: string;
  icon: LucideIcon;
  active: boolean;
  /** 收起时只渲染图标（文字由 tooltip 承担），链接仍占满 48px 宽保 44px 触达。 */
  collapsed?: boolean;
  onNavigate?: () => void;
  /** 激活指示条的共享布局作用域（桌面侧栏 / 移动抽屉各一份）。 */
  scope: string;
}) {
  const link = (
    <AppLink
      to={to}
      transition={false}
      aria-current={active ? "page" : undefined}
      // 收起时文字不渲染，可访问名靠 aria-label（否则读屏只读到一个空链接）。
      aria-label={collapsed ? label : undefined}
      onClick={onNavigate}
      className={cn(
        // 激活态不改 padding（旧实现 pl-4 → pl-3，实测图标与文字跳 4px），也不叠
        // bg-background-muted（那是 hover 态，叠上后激活与悬停长得一样）。
        // 激活信号只留两件：左边 3px 指示条 + 字重/前景色。
        "relative flex h-10 min-h-11 items-center gap-2.5 rounded-lg text-sm font-medium text-foreground-muted transition-colors hover:bg-background-muted hover:text-foreground-intense focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]",
        collapsed ? "justify-center px-0" : "pl-2 pr-3",
        active && "text-foreground-intense font-semibold",
      )}
    >
      {active ? (
        // 共享 layoutId：切页时指示条从旧导航项滑到新导航项，而不是瞬间消失再出现。
        //
        // 过渡走 CSS 令牌（--duration-base / --ease-out），**不用弹簧**：
        // DESIGN.md §6（2026-12-31 修订）把弹簧解禁到「指针跟随 / 拖拽 /
        // 展开回弹 / 图谱节点交互」四类**直接操作**反馈，**状态类动效一律不用** ——
        // 导航指示条表达的是「当前在哪」（系统状态），用弹簧会把它渲染成「还在动」。
        // 而旧的 spring（stiffness 520 / damping 38 / mass 0.7）是实现侧偷偷加的。
        // 改成令牌过渡后：时长与缓动全站统一，reduced-motion 的全局兜底也能压到终态。
        <motion.span
          layoutId={`${scope}-nav-indicator`}
          aria-hidden="true"
          className="absolute left-0 top-[calc(50%-0.625rem)] h-5 w-[3px] rounded-r-full bg-primary"
          transition={{ duration: motionTokens().base, ease: motionTokens().easeOut }}
        />
      ) : null}
      {/* 图标跟着「当前页」轻弹一下（scale 1 → 1.18 → 1，微微左倾）：
          指示条在滑、图标也得有反应，否则只剩一条线在动。
          用 motion/react 而不是引动画图标库：后者每包自带一份 motion 副本
          （实测单包 83KB，且不受根部 MotionConfig 管，reduced-motion 失效）。

          时长用 --duration-base（200ms），与上面指示条的滑动同档：两者是
          同一个「导航状态变了」的事件，时长必须一致。旧实现图标 360ms、
          指示条 200ms —— 同一刻发生两个速度，看着像没对齐。
          缓动同样走 --ease-out 令牌，不再写死 cubic-bezier 字面量。 */}
      <motion.span
        aria-hidden="true"
        className="flex shrink-0 items-center justify-center"
        animate={
          active ? { scale: [1, 1.18, 1], rotate: [0, -6, 0] } : { scale: 1, rotate: 0 }
        }
        transition={{ duration: motionTokens().base, ease: motionTokens().easeOut }}
      >
        <Icon aria-hidden="true" className="size-4 shrink-0" />
      </motion.span>
      {collapsed ? null : label}
    </AppLink>
  );

  // 收起时图标旁没有文字，用 tooltip 补上（TooltipProvider 在 main.tsx 根部）。
  if (!collapsed) return link;
  return (
    <Tooltip>
      <TooltipTrigger asChild>{link}</TooltipTrigger>
      <TooltipContent side="right">{label}</TooltipContent>
    </Tooltip>
  );
}
