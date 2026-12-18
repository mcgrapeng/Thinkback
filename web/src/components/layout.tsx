/** 应用外壳：桌面侧边导航（分组 + active 指示条）/ 移动顶栏（汉堡 → Sheet 抽屉）、
 * 暗色切换、跳过链接、顶部 fetch 进度条。 */

import { useEffect, useId, useState } from "react";
import { useLocation } from "@tanstack/react-router";
import { useIsFetching, useIsMutating } from "@tanstack/react-query";
import {
  Activity,
  Cable,
  Database,
  HelpCircle,
  ListTodo,
  Menu,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  ScrollText,
  Settings,
  ShieldAlert,
  Sun,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { AppLink } from "@/components/app-link";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { CommandPalette } from "@/components/command-palette";
import { OnboardingDialog, openOnboarding } from "@/components/onboarding-dialog";
import { ShortcutsDialog } from "@/components/shortcuts-dialog";
import { OfflineBanner } from "@/components/offline-banner";
import { useModalScrollLock } from "@/lib/use-modal-scroll-lock";

const NAV_GROUPS = [
  {
    label: "监控",
    items: [
      { to: "/", label: "总览", icon: Activity },
      { to: "/memories", label: "记忆浏览器", icon: Database },
      { to: "/tasks", label: "任务监控", icon: ListTodo },
    ],
  },
  {
    label: "治理",
    items: [
      { to: "/govern", label: "治理操作", icon: ShieldAlert },
      { to: "/audit", label: "审计日志", icon: ScrollText },
      { to: "/config", label: "系统配置", icon: Settings },
    ],
  },
  {
    label: "集成",
    items: [
      { to: "/integration", label: "接入协议", icon: Cable },
    ],
  },
] as const;

function useDarkMode() {
  const [dark, setDark] = useState(() =>
    typeof window !== "undefined"
      ? (localStorage.getItem("thinkback-admin-theme") ??
        (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) ===
        "dark"
      : false,
  );
  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
    localStorage.setItem("thinkback-admin-theme", dark ? "dark" : "light");
  }, [dark]);
  return { dark, toggle: () => setDark((value) => !value) };
}

const SIDEBAR_KEY = "thinkback-sidebar-collapsed";

/** 侧栏收放状态，默认收起。
 *
 * 固定 256px 宽时 7 个导航项只占到 y=530，下面整片是死的（实测）——运维台需要的是
 * 导航，不是常驻的 256px 装饰。收起成 64px 图标栏（图标 + tooltip），展开 152px。
 * 选择记进 localStorage。 */
function useSidebarCollapsed() {
  const [collapsed, setCollapsed] = useState(() =>
    typeof window !== "undefined" ? localStorage.getItem(SIDEBAR_KEY) !== "0" : true,
  );
  useEffect(() => {
    localStorage.setItem(SIDEBAR_KEY, collapsed ? "1" : "0");
  }, [collapsed]);
  return { collapsed, toggle: () => setCollapsed((value) => !value) };
}

/** logo 色带的四段（24×24 盒内，三角 6,6 / 18,6 / 12,18）。
 *
 * 一条连续色带绕三角一圈：边向外弓、转角是圆角，色调沿路径从浅到深流动（t0→t4）。
 * 环路的起点与终点都落在**右边那条边**上 —— 那里带宽收到 42%、色调从最暗一档
 * 翻回最浅一档。这一翻就是丝带翻面的样子，所以右边缘读起来是「折了一下」，
 * 而不是一条闭合的平环。
 *
 * 带宽 2.4（上一版 3.8），节点半径 1.7 / 2.1（上一版 2.8 / 3.5）—— 细带 + 小节点，
 * 让丝带本身成为主体。腰部收到 42% 但**不到零**：早期「翻面」版本把带宽收到零，
 * 28px 下三条带子断成六块碎块，三角读不出来。
 *
 * 四段各自跨越相邻两档色标（t0→t1 … t3→t4），所以每段一个 <linearGradient>、两端
 * 直接用 var(--brand-tN)，不需要 color-mix 插中间色。相邻两段共享完全相同的边缘
 * 端点，色调在接缝处连续 —— 生成器实测 3 条接缝 0 处不匹配。
 *
 * 路径由生成器按 28px 实际渲染尺寸做点抽稀后写死在这里（误差 ≤0.12px）。改形态时
 * 五处一起改：这里、web/index.html 两个图标、assets/hero.svg、assets/social-preview.svg。 */
const RIBBON_RUNS = [
  { d: "M15.2 11.5L12.6 14.2L12.6 14.3L12.5 14.4L12.4 14.5L11.7 14.7L11.6 14.6L11.6 14.5L11.5 14.4L9.6 15.9L10.3 16.9L10.4 16.9L10.5 17L10.5 17.1L10.6 17.2L10.7 17.2L10.8 17.3L11 17.4L11.1 17.5L11.2 17.5L11.4 17.6L11.5 17.6L11.7 17.6L11.8 17.7L12 17.7L12.2 17.7L12.3 17.6L12.5 17.6L12.6 17.6L12.8 17.5L12.9 17.5L13 17.4L13.1 17.3L13.3 17.3L13.4 17.2L13.4 17.1L13.5 17L13.6 17L13.7 16.9L13.8 16.8L16.1 11.9Z", x1: 15.6, y1: 11.7, x2: 10.6, y2: 15.1, t0: 0, t1: 1 },
  { d: "M11.5 14.4L11.4 14.3L11.3 14.2L8.6 8.9L8.6 8.7L8.6 8.6L8.6 8.5L8.5 8.4L8.3 7.7L5.9 8.1L9.6 15.9Z", x1: 10.6, y1: 15.1, x2: 7.1, y2: 7.9, t0: 1, t1: 2 },
  { d: "M8.3 7.7L9.1 7.2L9.2 7.2L9.3 7.2L9.4 7.2L9.6 7.1L9.7 7.1L13.7 6.9L14.3 4.6L7.6 5.1L7.5 5.1L7.4 5.1L7.3 5.2L7.2 5.2L7.1 5.3L7 5.4L6.9 5.4L6.8 5.5L6.7 5.6L6.6 5.7L6.5 5.8L6.4 5.9L6.3 6L6.2 6.1L6.2 6.2L6.1 6.3L6.1 6.5L6 6.6L6 6.7L5.9 6.8L5.9 7L5.9 7.1L5.9 7.2L5.9 7.3L5.8 7.4L5.8 7.5L5.9 7.7L5.9 7.8L5.9 7.9L5.9 8L5.9 8.1Z", x1: 7.1, y1: 7.9, x2: 14, y2: 5.8, t0: 2, t1: 3 },
  { d: "M13.7 6.9L14.2 7.1L14.3 7.1L14.4 7.1L14.5 7.2L14.7 7.2L14.8 7.2L15.5 8.3L15.5 8.4L15.4 8.5L15.4 8.6L14.5 11.2L16.7 12.2L18.1 7.9L18.1 7.8L18.1 7.6L18.2 7.5L18.2 7.4L18.1 7.3L18.1 7.2L18.1 7.1L18.1 6.9L18.1 6.8L18 6.7L18 6.6L17.9 6.4L17.9 6.3L17.8 6.2L17.8 6.1L17.7 6L17.6 5.9L17.5 5.8L17.4 5.7L17.3 5.6L17.2 5.5L17.1 5.4L17 5.4L16.9 5.3L16.8 5.2L16.7 5.2L16.6 5.1L16.5 5.1L16.4 5.1L16.3 5L14.3 4.6Z", x1: 14, y1: 5.8, x2: 15.6, y2: 11.7, t0: 3, t1: 4 },
] as const;

/** 汇聚节点：一圈圆环（evenodd 挖孔），而不是「圆盘 + 底色小圆」—— 后者会把
 *  logo 所在的底色硬编进去，放到另一种底色上就露馅。 */
const CONVERGENCE_RING =
  "M9.9 18a2.1 2.1 0 1 0 4.2 0a2.1 2.1 0 1 0 -4.2 0ZM11.2 18a0.9 0.9 0 1 0 1.7 0a0.9 0.9 0 1 0 -1.7 0Z";

function BrandMark({ collapsed = false }: { collapsed?: boolean }) {
  // 渐变 id 必须在文档内唯一：BrandMark 同时存在三处（移动顶栏 / 桌面侧栏 / 移动抽屉），
  // 写死 id 会让三处互相引用同一个 <linearGradient>，其中一处被卸载时另两处的填充
  // 会一起失效。useId 的返回值含冒号（`:r1:`），去掉才能安全拼进 url(#…)。
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  return (
    <div className="flex min-w-0 items-center gap-2.5">
      <svg
        aria-hidden="true"
        viewBox="0 0 24 24"
        className="size-7 shrink-0"
        fill="none"
      >
        <defs>
          {RIBBON_RUNS.map((run, i) => (
            <linearGradient
              key={i}
              id={`${uid}-r${i}`}
              gradientUnits="userSpaceOnUse"
              x1={run.x1}
              y1={run.y1}
              x2={run.x2}
              y2={run.y2}
            >
              <stop offset="0" style={{ stopColor: `var(--brand-t${run.t0})` }} />
              <stop offset="1" style={{ stopColor: `var(--brand-t${run.t1})` }} />
            </linearGradient>
          ))}
        </defs>
        {RIBBON_RUNS.map((run, i) => (
          <path key={i} d={run.d} fill={`url(#${uid}-r${i})`} />
        ))}
        {/* 两个源节点 */}
        <circle cx="6" cy="6" r="1.7" className="fill-brand-band" />
        <circle cx="18" cy="6" r="1.7" className="fill-brand-band" />
        {/* 汇聚节点：镂空一圈，跟两个源节点区分「汇总」语义 */}
        <path d={CONVERGENCE_RING} fillRule="evenodd" className="fill-brand-band" />
      </svg>
      {/* 收起时只留 logo 图形（图标栏 64px 装不下字标）。
          字标现在只有一个词、没有嵌套 <span>，truncate 直接落在 <p> 上即可
          （旧实现两个子元素时才需要 flex + 各自 truncate）。

          全局用 truncate 而非 nowrap：移动顶栏在 200% 根字号下靠它不把页面撑出
          横向滚动条（实测 390px 视口 + 32px 根字号 → scrollWidth 467px，7 页全部
          溢出；根因就是当时那条全局 nowrap）。桌面侧栏收窄到 152px 后字标可用
          112px，装 Caveat Brush 的 72.3px 刚好；但字体加载失败回退到 Fraunces
          时同一个词宽 100.9px，nowrap 会把字标顶出侧栏。 */}
      {collapsed ? null : (
        <p
          className="font-display min-w-0 truncate text-xl leading-none text-brand-ink"
        >
          Thinkback
        </p>
      )}
    </div>
  );
}

function NavLink({
  to,
  label,
  icon: Icon,
  active,
  collapsed,
  onNavigate,
}: {
  // 路由白名单而不是 string：<Link to> 的类型是字面量联合，宽化成 string 会报错。
  // 好处是侧栏里写错路径在编译期就红。
  to: (typeof NAV_GROUPS)[number]["items"][number]["to"];
  label: string;
  icon: typeof Activity;
  active: boolean;
  /** 收起时只渲染图标（文字由 tooltip 承担），链接仍占满 48px 宽保 44px 触达。 */
  collapsed?: boolean;
  onNavigate?: () => void;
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
        <span
          aria-hidden="true"
          className="absolute left-0 top-1/2 h-5 w-[3px] -translate-y-1/2 rounded-r-full bg-primary"
        />
      ) : null}
      <Icon aria-hidden="true" className="size-4 shrink-0" />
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

/** 全局控件（主题 / 产品引导 / 侧栏收放）。长在侧栏尾部，不占主区的一行。
 *
 * 旧实现把这三个 44px 图标按钮放在主区右上角的一条独立工具栏里 —— 那一行只为
 * 它们而存在（占掉 52px 高），而「侧栏」开关离开被它控制的东西跑到了主区，视觉上
 * 找不到归属。现在收回侧栏尾部竖直排列：展开态是整行「图标 + 文字」（控件自己有
 * 名字，不靠 tooltip 猜），收起态退回 44px 图标 + tooltip，与导航项同一套语言。
 *
 * 展开态文字限 4 字以内：152px 侧栏的内容区只有 128px，4 字 + 图标 + 间距 = 98px。 */
function SidebarControl({
  icon: Icon,
  label,
  collapsed,
  onClick,
  pressed,
  expanded,
}: {
  icon: typeof Sun;
  label: string;
  collapsed: boolean;
  onClick: () => void;
  /** 开关型控件（主题）的按下态。 */
  pressed?: boolean;
  /** 伸缩型控件（侧栏收放）的展开态。 */
  expanded?: boolean;
}) {
  const button = (
    <Button
      variant="ghost"
      size={collapsed ? "icon" : "default"}
      className={cn(
        "text-foreground-muted hover:text-foreground-intense",
        // 展开态与 NavLink 同一套内边距，图标左缘才能与导航图标对齐。
        collapsed ? "size-11" : "w-full justify-start gap-2.5 pl-2 pr-3",
      )}
      onClick={onClick}
      // 展开态文字就是可访问名，不再叠 aria-label（与 NavLink 同一处理）。
      aria-label={collapsed ? label : undefined}
      aria-pressed={pressed}
      aria-expanded={expanded}
    >
      <Icon aria-hidden="true" />
      {collapsed ? null : label}
    </Button>
  );

  // 收起态图标旁没有文字，用 tooltip 补上（TooltipProvider 在 main.tsx 根部）。
  if (!collapsed) return button;
  return (
    <Tooltip>
      <TooltipTrigger asChild>{button}</TooltipTrigger>
      <TooltipContent side="right">{label}</TooltipContent>
    </Tooltip>
  );
}

function ThemeButton({
  dark,
  toggle,
  collapsed = true,
}: {
  dark: boolean;
  toggle: () => void;
  /** 移动端只有图标位置，桌面侧栏展开时给文字。 */
  collapsed?: boolean;
}) {
  return (
    <SidebarControl
      collapsed={collapsed}
      icon={dark ? Sun : Moon}
      label="主题"
      pressed={dark}
      onClick={toggle}
    />
  );
}

export function Layout({ children }: { children: React.ReactNode }) {
  // 模态期间锁住 html 滚动 + 给背景加 aria-hidden。
  // Radix 只锁 body，真正滚动的 html 仍是 visible → 背景在抽屉后继续滚。
  useModalScrollLock();
  const { dark, toggle } = useDarkMode();
  const { collapsed, toggle: toggleSidebar } = useSidebarCollapsed();
  const location = useLocation();
  const [navOpen, setNavOpen] = useState(false);
  // 快捷键面板（? 打开）。旧实现引导页列了「? 打开快捷键列表」但全站没有
  // 任何 ? 的 keydown 处理 —— 实测按 ? 什么都不发生。
  const [shortcutsOpen, setShortcutsOpen] = useState(false);

  // ? 打开快捷键面板。有文本输入焦点时让路 —— 否则用户打字会打出问号。
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "?") return;
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      ) {
        return;
      }
      // 已有弹层打开时不抢：Radix 的 dismissable-layer 在 document 的 capture
      // 阶段处理 Escape，不影响这里；但同时开两个模态会让人困惑。
      if (document.querySelector("[role='dialog'][data-state='open']")) return;
      event.preventDefault();
      setShortcutsOpen((v) => !v);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  const isFetching = useIsFetching();
  // 进度条也要算 mutation：旧实现只用 useIsFetching()（只数 query），
  // 治理操作（mutation）期间进度条不亮 —— 而那正是用户最需要反馈的时候。
  const isMutating = useIsMutating();

  const active = (to: string) =>
    to === "/" ? location.pathname === "/" : location.pathname.startsWith(to);

  // 移动端 Sheet 里始终展开（抽屉是临时层，不值得再做一套图标态）。
  const navList = (onNavigate?: () => void, isCollapsed = false) => (
    <>
      {NAV_GROUPS.map((group) => (
        <div key={group.label} className="flex flex-col gap-1">
          {/* 分组标题是中文（「监控」/「治理」/「集成」）：不加 tracking-wider。
              字距只对拉丁字母有效，汉字加字距会被拉散（实测 0.96px）。
              收起时隐藏（64px 装不下，且图标已靠 tooltip 说明）。 */}
          {isCollapsed ? null : (
            <p className="px-2 pb-1 text-xs font-medium text-foreground-soft">
              {group.label}
            </p>
          )}
          {group.items.map(({ to, label, icon }) => (
            <NavLink
              key={to}
              to={to}
              label={label}
              icon={icon}
              active={active(to)}
              collapsed={isCollapsed}
              onNavigate={onNavigate}
            />
          ))}
        </div>
      ))}
    </>
  );

  return (
    // --sidebar-w：侧栏与底部选中条的宽度唯一真源。
    // 收起 64px / 展开 152px，写在壳上（inline style）供两处共用。
    <div
      className="min-h-[100dvh] bg-background"
      style={{ "--sidebar-w": collapsed ? "64px" : "152px" } as React.CSSProperties}
    >
      {/* 网络状态：离线时明确告知「数据是旧的」（旧实现完全无感知）。 */}
      <OfflineBanner />
      {/* 应用外壳：onboarding 模态打开时会被打上 aria-hidden（背景不可被读屏读穿）。 */}
      <div id="app-shell">
      {/* 全局 fetch 进度条：任何 query 正在 refetch 时顶部出现。
          内层动画只在真正显示时才渲染：旧实现常驻一个
          `animate-[fetch-bar_1.1s_ease-in-out_infinite]` 的 div，即使 opacity:0
          也在跑（实测：空闲页面 document.getAnimations() 始终报 1 个 running）。
          无限动画在不可见时仍然耗 CPU，也算一种持续的注意力捕获。 */}
      {isFetching > 0 || isMutating > 0 ? (
        <div
          aria-hidden="true"
          className="fixed left-0 right-0 top-0 z-50 h-0.5 overflow-hidden bg-transparent"
        >
          <div className="h-full w-1/3 origin-left animate-[fetch-bar_1.1s_ease-in-out_infinite] bg-primary" />
        </div>
      ) : null}
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded-md focus:bg-primary focus:px-3 focus:py-2 focus:text-primary-foreground"
      >
        跳到主内容
      </a>
      <div className="flex min-h-[100dvh] flex-col md:flex-row">
        {/* 移动顶栏：汉堡 + 标题 + 主题切换 */}
        <header className="sticky top-0 z-40 flex items-center justify-between border-b border-border bg-background px-2 py-1.5 md:hidden">
          <div className="flex min-w-0 items-center gap-1">
            <Button
              variant="ghost"
              size="icon"
              className="size-11 shrink-0 text-foreground-muted"
              aria-label="打开导航菜单"
              aria-expanded={navOpen}
              onClick={() => setNavOpen(true)}
            >
              <Menu aria-hidden="true" />
            </Button>
            <BrandMark />
          </div>
          <ThemeButton dark={dark} toggle={toggle} />
        </header>

        {/* 桌面侧边栏 */}
        <nav
          aria-label="主导航"
          // 旧实现是 position: static：滚到 scrollY=588 后整个侧栏滚出视口
          // （nav.top = -588），主题切换按钮靠 flex 勉强留在 top:736，视口再矮就掉出去。
          // sticky + 视口高 + 自滚动：导航始终可见，mt-auto 的主题按钮留在底部。
          //
          // 用 100dvh 而非 h-screen：iOS Safari 地址栏伸缩时 vh 不变，sticky 侧栏
          // 高度与实际可见高度不符，底部主题按钮被推出屏幕。
          //
          // 宽度：收起 64px（图标栏）/ 展开 152px。固定 256px 时 7 个导航项只占到
          // y=530，下面整片是死的（实测）——窄屏下主区多回 192px。
          // 152px 按内容量出来：导航项要 pl-2(8) + 图标(16) + gap(10) + 最宽标签
          // 「记忆浏览器」(70) + pr-3(12) = 116px；字标行要 logo(28) + gap(10) +
          // Caveat Brush 的「Thinkback」(72.3) = 110.3px。208px 里多出的是死区。
          // 宽度读 --sidebar-w（由 Layout 按 collapsed 状态写在壳上）：
          // 记忆页底部选中条读同一个变量，避免两处宽度各写一份而错位
          // （旧实现选中条写死 md:left-64=256px，侧栏却是 64/208px）。
          className={cn(
            "hidden shrink-0 flex-col gap-5 border-r border-border bg-background-subtle py-5 transition-[width] duration-200 md:flex md:sticky md:top-0 md:h-[100dvh] md:overflow-y-auto md:w-[var(--sidebar-w)]",
            // 展开态 px-3（不是 px-4）：152px 扣掉两侧 24px 后内容区 128px，
            // 导航项 116px 与字标行 110.3px 都装得下；px-4 会把内容区压到 120px，
            // 而品牌行自带 px-2，再扣 16px 字标只剩 104px 就装不下了。
            collapsed ? "px-2" : "px-3",
          )}
        >
          <div className={cn("pb-1 pt-1", collapsed ? "flex justify-center" : "px-2")}>
            <BrandMark collapsed={collapsed} />
          </div>
          {navList(undefined, collapsed)}
          <div
            className={cn(
              "mt-auto flex flex-col gap-1 border-t border-border pt-3",
              collapsed && "items-center",
            )}
          >
            <ThemeButton dark={dark} toggle={toggle} collapsed={collapsed} />
            <SidebarControl
              icon={HelpCircle}
              label="产品引导"
              collapsed={collapsed}
              onClick={openOnboarding}
            />
            <SidebarControl
              icon={collapsed ? PanelLeftOpen : PanelLeftClose}
              label={collapsed ? "展开侧栏" : "收起侧栏"}
              collapsed={collapsed}
              expanded={!collapsed}
              onClick={toggleSidebar}
            />
          </div>
        </nav>

        {/* 移动导航抽屉 */}
        <Sheet open={navOpen} onOpenChange={setNavOpen}>
          <SheetContent side="left" className="w-72 gap-0 p-0 sm:max-w-72">
            <SheetHeader className="border-b border-border pb-3">
              <SheetTitle className="sr-only">Thinkback 治理台</SheetTitle>
              <SheetDescription className="sr-only">主导航</SheetDescription>
              <BrandMark />
            </SheetHeader>
            <nav aria-label="移动导航" className="flex flex-col gap-4 overflow-y-auto p-3">
              {navList(() => setNavOpen(false))}
            </nav>
            <div className="mt-auto flex flex-col gap-1 border-t border-border px-3 py-2">
              {/* 抽屉里的导航是展开态（带文字），底部控件也跟展开态一套，
                  不再退回只有图标的形态（图标形态会额外弹 tooltip 气泡）。 */}
              <ThemeButton dark={dark} toggle={toggle} collapsed={false} />
              <SidebarControl
                icon={HelpCircle}
                label="产品引导"
                collapsed={false}
                onClick={openOnboarding}
              />
            </div>
          </SheetContent>
        </Sheet>

        {/* 主区。全局控件（主题 / 引导 / 侧栏收放）都在侧栏尾部，这里不再开一条
            工具栏 —— 那一行只为图标而存在，它跟着内容滚走，桌面仍然没有吸顶栏，
            memories.tsx 的 md:scroll-mt-6 不用改。 */}
        <main
          id="main"
          tabIndex={-1}
          className="min-w-0 flex-1 mx-auto w-full max-w-[1400px] p-4 md:p-6 lg:p-8"
        >
          {children}
        </main>
      </div>
      </div>
      <CommandPalette />
      <ShortcutsDialog open={shortcutsOpen} onOpenChange={setShortcutsOpen} />
      <OnboardingDialog />
    </div>
  );
}
