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
 * 导航，不是常驻的 256px 装饰。收起成 64px 图标栏（图标 + tooltip），展开 208px。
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

function BrandMark({ collapsed = false, responsive = false }: { collapsed?: boolean; responsive?: boolean }) {
  return (
    <div className="flex min-w-0 items-center gap-2.5">
      <svg
        aria-hidden="true"
        viewBox="0 0 24 24"
        className="size-7 shrink-0"
        fill="none"
        strokeLinecap="round"
      >
        {/* 三角形态：单色 brand（连线用透明度分层，不再靠青→蓝→紫色相区分）。
            旧实现是 #06B6D4 / #3B82F6 / #8B5CF6 三色（饱和度 89–95%），是全 UI
            唯一彩色元素，与黑白 primary 两套语言并存。收敛成单色后色相 220 落在
            语义色空档，饱和度 64%。 */}
        <line x1="6" y1="6" x2="12" y2="18" className="stroke-brand" strokeWidth="1.8" opacity="0.75" />
        <line x1="18" y1="6" x2="12" y2="18" className="stroke-brand" strokeWidth="1.8" opacity="0.75" />
        <line x1="6" y1="6" x2="18" y2="6" className="stroke-brand" strokeWidth="1.5" opacity="0.4" />
        {/* 两个源节点 */}
        <circle cx="6" cy="6" r="2.6" className="fill-brand" />
        <circle cx="18" cy="6" r="2.6" className="fill-brand" />
        {/* 汇聚节点：镂空一圈，跟两个源节点区分「汇总」语义 */}
        <circle cx="12" cy="18" r="3.2" className="fill-brand" />
        <circle cx="12" cy="18" r="1.3" className="fill-background-subtle" />
      </svg>
      {/* 收起时只留 logo 图形（图标栏 64px 装不下「Thinkback · 治理台」）。
          展开 208px 时也要 nowrap：实测不加会折成「Thinkback · 治理」+「台」两行。

          移动顶栏用 responsive 模式（truncate）：全局 nowrap 在 200% 根字号下
          会把整个页面撑出横向滚动条（实测 390px 视口 + 32px 根字号 →
          scrollWidth 467px，7 页全部溢出；根因就是这一行）。 */}
      {collapsed ? null : (
        <p
          className={cn(
            "text-sm font-semibold text-foreground-intense",
            // truncate 在嵌套 inline 元素上不生效：text-overflow 只裁剪**单个**
            // 行内盒子，嵌套的 <span> 会把它撑开（实测 200% 根字号下
            // <p> right=312 但内部 span right=435，整页横向溢出）。
            // 改成 flex：两个子元素各自可收缩，span 单独 truncate。
            responsive ? "flex min-w-0 items-center gap-0.5" : "whitespace-nowrap",
          )}
        >
          <span className={cn(responsive && "truncate")}>Thinkback</span>
          <span className={cn("font-normal text-foreground-muted", responsive && "truncate")}>
            · 治理台
          </span>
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

function ThemeButton({ dark, toggle }: { dark: boolean; toggle: () => void }) {
  return (
    <Button
      variant="ghost"
      size="icon"
      className="size-11 text-foreground"
      onClick={toggle}
      aria-label={dark ? "切换到浅色模式" : "切换到深色模式"}
      aria-pressed={dark}
    >
      {dark ? <Sun aria-hidden="true" /> : <Moon aria-hidden="true" />}
    </Button>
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
    // 收起 64px / 展开 208px，写在壳上（inline style）供两处共用。
    <div
      className="min-h-[100dvh] bg-background"
      style={{ "--sidebar-w": collapsed ? "64px" : "208px" } as React.CSSProperties}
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
            <BrandMark responsive />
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
          // 宽度：收起 64px（图标栏）/ 展开 208px。固定 256px 时 7 个导航项只占到
          // y=530，下面整片是死的（实测）——窄屏下主区多回 192px。
          // 宽度读 --sidebar-w（由 Layout 按 collapsed 状态写在壳上）：
          // 记忆页底部选中条读同一个变量，避免两处宽度各写一份而错位
          // （旧实现选中条写死 md:left-64=256px，侧栏却是 64/208px）。
          className={cn(
            "hidden shrink-0 flex-col gap-5 border-r border-border bg-background-subtle py-5 transition-[width] duration-200 md:flex md:sticky md:top-0 md:h-[100dvh] md:overflow-y-auto md:w-[var(--sidebar-w)]",
            collapsed ? "px-2" : "px-4",
          )}
        >
          <div className={cn("pb-1 pt-1", collapsed ? "flex justify-center" : "px-2")}>
            <BrandMark collapsed={collapsed} />
          </div>
          {navList(undefined, collapsed)}
          <div
            className={cn(
              "mt-auto flex items-center px-2",
              collapsed ? "flex-col gap-1" : "justify-between",
            )}
          >
            <Button
              variant="ghost"
              size="icon"
              className="size-11 text-foreground-muted"
              onClick={openOnboarding}
              aria-label="重新打开产品引导"
            >
              <HelpCircle aria-hidden="true" />
            </Button>
            <ThemeButton dark={dark} toggle={toggle} />
            <Button
              variant="ghost"
              size="icon"
              className="size-11 text-foreground-muted"
              onClick={toggleSidebar}
              aria-label={collapsed ? "展开侧栏" : "收起侧栏"}
              aria-expanded={!collapsed}
            >
              {collapsed ? (
                <PanelLeftOpen aria-hidden="true" />
              ) : (
                <PanelLeftClose aria-hidden="true" />
              )}
            </Button>
          </div>
        </nav>

        {/* 移动导航抽屉 */}
        <Sheet open={navOpen} onOpenChange={setNavOpen}>
          <SheetContent side="left" className="w-72 gap-0 p-0 sm:max-w-72">
            <SheetHeader className="border-b border-border pb-3">
              <SheetTitle className="sr-only">Thinkback 治理台</SheetTitle>
              <SheetDescription className="sr-only">主导航</SheetDescription>
              <BrandMark responsive />
            </SheetHeader>
            <nav aria-label="移动导航" className="flex flex-col gap-4 overflow-y-auto p-3">
              {navList(() => setNavOpen(false))}
            </nav>
            <div className="mt-auto border-t border-border px-3 py-2">
              <ThemeButton dark={dark} toggle={toggle} />
            </div>
          </SheetContent>
        </Sheet>

        <main id="main" tabIndex={-1} className="min-w-0 flex-1 mx-auto w-full max-w-[1400px] p-4 md:p-6 lg:p-8">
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
