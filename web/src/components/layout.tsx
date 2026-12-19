/** 应用外壳：桌面侧边导航（分组 + active 指示条）/ 移动顶栏（汉堡 → Sheet 抽屉）、
 * 暗色切换、跳过链接、顶部 fetch 进度条。 */

import { useEffect, useState } from "react";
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

/** 标记：一根线从外框右上角起笔，逆时针绕两圈，落在中心核心上。
 *  形上是「回」字（回想 = think back）与回纹；线 = 溯源路径，核心 = 被验证过的那条记忆。
 *  小尺寸切法（24 盒内 18 单位墨迹）：线宽 2.29、间隙 1.53 —— 常规切法 1.87 / 1.87
 *  在 28px 下会糊成一团。线尾压在核心下 0.23 单位，两色版没有接缝。
 *  与 assets/hero.svg、assets/social-preview.svg、web/index.html 的两个图标同源
 *  （小尺寸切法：256 盒内线宽 30 / 间隙 20 / 边距 10）；改形态时四处一起改。 */
const MARK_LINE =
  "M3 3L3 21L21 21L21 6.81L6.81 6.81L6.81 17.19L17.19 17.19L17.19 10.86L13.14 10.86L13.14 13.14L14.9 13.14L14.9 14.9L9.1 14.9L9.1 9.1L18.71 9.1L18.71 18.71L5.29 18.71L5.29 5.29L19.86 5.29L19.86 3L3 3Z";

/** 核心：实心方块，唯一的彩色部件。 */
const MARK_CORE = "M13.37 10.63L13.37 13.37L10.63 13.37L10.63 10.63L13.37 10.63Z";

/** 字标「Thinkback」：构造几何，不是字体 —— 9 个字母由同一线宽（升部 150 单位上
 *  17 单位）、同一组半径与精确角度建成，合成一条 evenodd 路径（12 段：3 个字母各拆
 *  两段，字母之间包围盒互不相交，evenodd 不会多挖洞）。任何机器上都不依赖字体文件，
 *  也无法用现成字体敲出来。与 assets/hero.svg、assets/social-preview.svg 里的字标同源。
 *  路径存的是设计空间 ×0.9：升部 135、线宽 15.3、x 高 90、圆形字过冲 1.34。
 *  viewBox 取**墨迹包围盒**（32 32 750.09 136.35，墨迹比 5.5:1），所以宽度类等于
 *  墨迹宽度：w-18（72px）时墨迹高 13.1px、线宽 1.47px。 */
const WORDMARK =
  "M78.35 167L63.05 167L63.05 47.3L32 47.3L32 32L109.4 32L109.4 47.3L78.35 47.3L78.35 167ZM136.4 81.99A35.55 35.55 0 0 1 192.2 111.2L192.2 167L176.9 167A443.06 443.06 0 0 0 176.8 109.22A20.25 20.25 0 0 0 136.4 111.2L136.4 167L121.1 167L121.1 32L136.4 32L136.4 81.99ZM214.7 167L214.7 77L230 77L230 167L214.7 167ZM213.02 50.67L213.02 32L231.68 32L231.68 50.67L213.02 50.67ZM271.17 81.99A35.55 35.55 0 0 1 326.97 111.2L326.97 167L311.67 167A443.06 443.06 0 0 0 311.57 109.22A20.25 20.25 0 0 0 271.17 111.2L271.17 167L255.87 167L255.87 77L271.17 77L271.17 81.99ZM364.77 104.03L385.31 77L404.52 77L370.32 122L370.91 122L410.51 167L390.13 167L364.77 138.18L364.77 167L349.47 167L349.47 32L364.77 32L364.77 104.03ZM434.16 87.6A46.35 46.35 0 1 1 434.16 156.4L434.16 167L418.86 167L418.86 32L434.16 32L434.16 87.6ZM496.19 119.97A31.05 31.05 0 1 0 496.24 120.98L496.19 119.97ZM598.86 87.6L598.86 77L614.16 77L614.16 167L598.86 167L598.86 156.4A46.35 46.35 0 1 1 598.86 87.6ZM598.79 119.97A31.05 31.05 0 1 0 598.84 120.98L598.79 119.97ZM709.35 153.01A46.35 46.35 0 1 1 709.35 90.99L697.98 101.23A31.05 31.05 0 1 0 697.98 142.77L709.35 153.01ZM736.35 104.03L756.89 77L776.11 77L741.91 122L742.49 122L782.09 167L761.71 167L736.35 138.18L736.35 167L721.05 167L721.05 32L736.35 32L736.35 104.03Z";

function BrandMark({ collapsed = false }: { collapsed?: boolean }) {
  return (
    <div className="flex min-w-0 items-center gap-2.5">
      <svg aria-hidden="true" viewBox="0 0 24 24" className="size-7 shrink-0" fill="none">
        {/* 线跟随前景色（亮 #101828 / 暗 #fafafa），不写死颜色 */}
        <path d={MARK_LINE} className="fill-foreground-intense" />
        {/* 核心用品牌色基准：单值跨主题，侧栏上 4.41:1（亮）/ 4.11:1（暗） */}
        <path d={MARK_CORE} className="fill-brand" />
      </svg>
      {/* 收起时只留标记（图标栏 64px 装不下字标）。
          字标是构造几何（WORDMARK），不是字体：宽度 w-18 = 4.5rem（72px @16px 根字号，
          随根字号缩放），高度由 viewBox 的墨迹比例自动得出（13.1px）。
          min-w-0 让它在装不下时**收缩**而不是撑破：200% 根字号下桌面侧栏内容区只有
          71px，标记 56 + gap 20 已经超出，字标收缩到 0 —— 旧实现 `<p className="truncate">`
          是同一行为。移动顶栏同样靠它不把页面撑出横向滚动条。

          role="img" + aria-label：字标现在是图形，读屏仍要拿到产品名（旧实现是
          `<p>Thinkback</p>`，可访问名就是文本）。旁边的标记是 aria-hidden，不重复。 */}
      {collapsed ? null : (
        <svg
          role="img"
          aria-label="Thinkback"
          viewBox="32 32 750.09 136.35"
          className="h-auto w-18 min-w-0"
          fill="none"
        >
          <path d={WORDMARK} fillRule="evenodd" className="fill-foreground-intense" />
        </svg>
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
          // 「记忆浏览器」(70) + pr-3(12) = 116px；品牌行要标记(28) + gap(10) +
          // 构造字标 w-18(72) = 110px。208px 里多出的是死区。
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
