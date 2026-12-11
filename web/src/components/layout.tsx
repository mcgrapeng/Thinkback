/** 应用外壳：桌面侧边导航（分组 + active 指示条）/ 移动顶栏（汉堡 → Sheet 抽屉）、
 * 暗色切换、跳过链接、顶部 fetch 进度条。 */

import { useEffect, useState } from "react";
import { useLocation } from "@tanstack/react-router";
import { useIsFetching } from "@tanstack/react-query";
import {
  Activity,
  Cable,
  Database,
  HelpCircle,
  ListTodo,
  Menu,
  Moon,
  ScrollText,
  Settings,
  ShieldAlert,
  Sun,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { AppLink } from "@/components/app-link";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { CommandPalette } from "@/components/command-palette";
import { OnboardingDialog, openOnboarding } from "@/components/onboarding-dialog";
import { OfflineBanner } from "@/components/offline-banner";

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

function BrandMark({ compact = false }: { compact?: boolean }) {
  return (
    <div className="flex items-center gap-2.5">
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
      <p
        className={cn(
          "text-sm font-semibold text-foreground-intense",
          compact && "text-[0.8125rem]",
        )}
      >
        Thinkback
        <span className="font-normal text-foreground-muted"> · 治理台</span>
      </p>
    </div>
  );
}

function NavLink({
  to,
  label,
  icon: Icon,
  active,
  onNavigate,
}: {
  // 路由白名单而不是 string：<Link to> 的类型是字面量联合，宽化成 string 会报错。
  // 好处是侧栏里写错路径在编译期就红。
  to: (typeof NAV_GROUPS)[number]["items"][number]["to"];
  label: string;
  icon: typeof Activity;
  active: boolean;
  onNavigate?: () => void;
}) {
  return (
    <AppLink
      to={to}
      aria-current={active ? "page" : undefined}
      onClick={onNavigate}
      className={cn(
        "relative flex h-10 min-h-11 items-center gap-2.5 rounded-lg pl-4 pr-3 text-sm font-medium text-foreground-muted transition-colors hover:bg-background-muted hover:text-foreground-intense focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]",
        active && "bg-background-muted pl-3 text-foreground-intense font-semibold",
      )}
    >
      {active ? (
        <span
          aria-hidden="true"
          className="absolute left-0 top-1/2 h-5 w-[3px] -translate-y-1/2 rounded-r-full bg-primary"
        />
      ) : null}
      <Icon aria-hidden="true" className="size-4" />
      {label}
    </AppLink>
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
  const { dark, toggle } = useDarkMode();
  const location = useLocation();
  const [navOpen, setNavOpen] = useState(false);
  const isFetching = useIsFetching();

  const active = (to: string) =>
    to === "/" ? location.pathname === "/" : location.pathname.startsWith(to);

  const navList = (onNavigate?: () => void) => (
    <>
      {NAV_GROUPS.map((group) => (
        <div key={group.label} className="flex flex-col gap-0.5">
          {/* 分组标题是中文（「监控」/「治理」/「集成」）：不加 tracking-wider。
              字距只对拉丁字母有效，汉字加字距会被拉散（实测 0.96px）。 */}
          <p className="px-3 pb-1 text-xs font-medium text-foreground-soft">
            {group.label}
          </p>
          {group.items.map(({ to, label, icon }) => (
            <NavLink
              key={to}
              to={to}
              label={label}
              icon={icon}
              active={active(to)}
              onNavigate={onNavigate}
            />
          ))}
        </div>
      ))}
    </>
  );

  return (
    <div className="min-h-[100dvh] bg-background">
      {/* 网络状态：离线时明确告知「数据是旧的」（旧实现完全无感知）。 */}
      <OfflineBanner />
      {/* 应用外壳：onboarding 模态打开时会被打上 aria-hidden（背景不可被读屏读穿）。 */}
      <div id="app-shell">
      {/* 全局 fetch 进度条：任何 query 正在 refetch 时顶部出现 */}
      <div
        aria-hidden="true"
        className={cn(
          "fixed left-0 right-0 top-0 z-50 h-0.5 overflow-hidden bg-transparent transition-opacity",
          isFetching > 0 ? "opacity-100" : "opacity-0",
        )}
      >
        <div className="h-full w-1/3 origin-left animate-[fetch-bar_1.1s_ease-in-out_infinite] bg-primary" />
      </div>
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded-md focus:bg-primary focus:px-3 focus:py-2 focus:text-primary-foreground"
      >
        跳到主内容
      </a>
      <div className="flex min-h-[100dvh] flex-col md:flex-row">
        {/* 移动顶栏：汉堡 + 标题 + 主题切换 */}
        <header className="sticky top-0 z-40 flex items-center justify-between border-b border-border bg-background px-2 py-1.5 md:hidden">
          <div className="flex items-center gap-1">
            <Button
              variant="ghost"
              size="icon"
              className="size-11 text-foreground-muted"
              aria-label="打开导航菜单"
              aria-expanded={navOpen}
              onClick={() => setNavOpen(true)}
            >
              <Menu aria-hidden="true" />
            </Button>
            <BrandMark compact />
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
          className="hidden shrink-0 flex-col gap-6 border-r border-border bg-background-subtle p-5 md:flex md:sticky md:top-0 md:h-[100dvh] md:w-64 md:overflow-y-auto"
        >
          <div className="px-1 pb-1 pt-1">
            <BrandMark />
          </div>
          {navList()}
          <div className="mt-auto flex items-center justify-between px-1">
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
      <OnboardingDialog />
    </div>
  );
}
