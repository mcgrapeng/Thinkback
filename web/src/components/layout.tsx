/** 应用外壳：桌面侧边导航（分组 + active 指示条）/ 移动顶栏（汉堡 → Sheet 抽屉）、
 * 暗色切换、跳过链接、顶部 fetch 进度条。 */

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useLocation } from "@tanstack/react-router";
import { useIsFetching, useIsMutating } from "@tanstack/react-query";
import {
  Activity,
  Cable,
  Database,
  HelpCircle,
  Languages,
  ListTodo,
  Menu,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  ScrollText,
  Settings,
  ShieldAlert,
  Sun,
  Waypoints,
} from "lucide-react";
import { cn } from "@/lib/utils";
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
import { LayoutGroup } from "motion/react";
import { NavLink } from "@/components/nav-link";
import { currentLocale, setLocale, type Locale } from "@/lib/i18n";

const NAV_GROUPS = [
  {
    label: "监控",
    items: [
      { to: "/", label: "总览", icon: Activity },
      { to: "/memories", label: "记忆浏览器", icon: Database },
      { to: "/graph", label: "记忆图谱", icon: Waypoints },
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

/** 全局控件（主题 / 产品引导 / 侧栏收放）。长在侧栏尾部，不占主区的一行。
 *
 * 旧实现把这三个 44px 图标按钮放在主区右上角的一条独立工具栏里 —— 那一行只为
 * 它们而存在（占掉 52px 高），而「侧栏」开关离开被它控制的东西跑到了主区，视觉上
 * 找不到归属。
 *
 * 现在收回侧栏尾部，但**不再是整行带文字的导航项**：那跟上面的导航同形同重，看着
 * 就是多了三个菜单项（主流的做法也不是这样 —— shadcn/ui 的 SidebarFooter 是紧凑
 * 图标 / 单个菜单触发器，VS Code 的 activity bar 底部也只有图标）。
 * 改成图标按钮 + tooltip：展开态横排一行（三个），收起态竖着一列，与导航
 * 区分得开；名字靠 tooltip，不占行宽。 */
function SidebarControl({
  icon: Icon,
  label,
  onClick,
  pressed,
  expanded,
  text,
  lang,
}: {
  icon: typeof Sun;
  label: string;
  onClick: () => void;
  /** 开关型控件（主题）的按下态。 */
  pressed?: boolean;
  /** 伸缩型控件（侧栏收放）的展开态。 */
  expanded?: boolean;
  /** 语言切换按钮上的可见文字（目标语言名）。 */
  text?: string;
  lang?: string;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          variant="ghost"
          size="icon"
          className="size-11 text-foreground-muted hover:text-foreground-intense"
          onClick={onClick}
          aria-label={label}
          aria-pressed={pressed}
          aria-expanded={expanded}
        >
          {text ? (
            <span lang={lang} className="text-xs font-medium leading-none">
              {text}
            </span>
          ) : (
            <Icon aria-hidden="true" />
          )}
        </Button>
      </TooltipTrigger>
      <TooltipContent side="top">{label}</TooltipContent>
    </Tooltip>
  );
}

function ThemeButton({
  dark,
  toggle,
}: {
  dark: boolean;
  toggle: () => void;
}) {
  const { t } = useTranslation();
  return (
    <SidebarControl
      icon={dark ? Sun : Moon}
      label={t(dark ? "切到浅色" : "切到暗色")}
      pressed={dark}
      onClick={toggle}
    />
  );
}

/** 语言切换：简体中文 ↔ English。
 *
 * 两态按钮而不是下拉：只有两种语言，多一次点击换不来任何东西。
 * 按钮上写的是**目标语言**的短码（中文界面写 EN，英文界面写 中）——
 * 44px 的按钮装不下 "English" / "简体中文" 全名，全名放 tooltip 与 aria-label。
 * `lang` 让读屏用目标语言的发音念那个字。
 * 收起成图标栏时连短码也放不下，退回 Languages 图标（名字仍由 aria-label 给）。 */
const NEXT_LOCALE: Record<Locale, Locale> = { "zh-CN": "en", en: "zh-CN" };

export function LocaleButton({ collapsed = false }: { collapsed?: boolean }) {
  const { t } = useTranslation();
  const locale = currentLocale();
  const next = NEXT_LOCALE[locale];
  const nextName = next === "en" ? "English" : "简体中文";
  return (
    <SidebarControl
      icon={Languages}
      label={t("切换语言到 {{language}}", { language: nextName })}
      text={collapsed ? undefined : t(next === "en" ? "EN" : "ZH")}
      lang={collapsed ? undefined : next}
      onClick={() => setLocale(next)}
    />
  );
}

export function Layout({ children }: { children: React.ReactNode }) {
  // 模态期间锁住 html 滚动 + 给背景加 aria-hidden。
  // Radix 只锁 body，真正滚动的 html 仍是 visible → 背景在抽屉后继续滚。
  useModalScrollLock();
  const { t } = useTranslation();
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
  // scope：桌面侧栏与移动抽屉是两棵同时存在的树（移动端侧栏只是 CSS hidden），
  // layoutId 必须按 scope 隔离，否则两处的激活指示条会抢同一个共享布局。
  const navList = (onNavigate?: () => void, isCollapsed = false, scope = "nav") => (
    <LayoutGroup id={`nav-${scope}`}>
      {NAV_GROUPS.map((group) => (
        <div key={group.label} className="flex flex-col gap-1">
          {/* 分组标题是中文（「监控」/「治理」/「集成」）：不加 tracking-wider。
              字距只对拉丁字母有效，汉字加字距会被拉散（实测 0.96px）。
              收起时隐藏（64px 装不下，且图标已靠 tooltip 说明）。 */}
          {isCollapsed ? null : (
            <p className="px-2 pb-1 text-xs font-medium text-foreground-soft">
              {t(group.label)}
            </p>
          )}
          {group.items.map(({ to, label, icon }) => (
            <NavLink
              key={to}
              to={to}
              label={t(label)}
              icon={icon}
              active={active(to)}
              collapsed={isCollapsed}
              onNavigate={onNavigate}
              scope={scope}
            />
          ))}
        </div>
      ))}
    </LayoutGroup>
  );

  return (
    // --sidebar-w：侧栏与底部选中条的宽度唯一真源。
    // 收起 64px / 展开 152px，写在壳上（inline style）供两处共用。
    <div
      className="min-h-[100dvh] bg-background"
      style={{ "--sidebar-w": collapsed ? "64px" : "168px" } as React.CSSProperties}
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
        {t("跳到主内容")}
      </a>
      <div className="flex min-h-[100dvh] flex-col md:flex-row">
        {/* 移动顶栏：汉堡 + 标题 + 主题切换 */}
        <header className="sticky top-0 z-40 flex items-center justify-between border-b border-border bg-background px-2 py-1.5 md:hidden">
          <div className="flex min-w-0 items-center gap-1">
            <Button
              variant="ghost"
              size="icon"
              className="size-11 shrink-0 text-foreground-muted"
              aria-label={t("打开导航菜单")}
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
          aria-label={t("主导航")}
          // 旧实现是 position: static：滚到 scrollY=588 后整个侧栏滚出视口
          // （nav.top = -588），主题切换按钮靠 flex 勉强留在 top:736，视口再矮就掉出去。
          // sticky + 视口高 + 自滚动：导航始终可见，mt-auto 的主题按钮留在底部。
          //
          // 用 100dvh 而非 h-screen：iOS Safari 地址栏伸缩时 vh 不变，sticky 侧栏
          // 高度与实际可见高度不符，底部主题按钮被推出屏幕。
          //
          // 宽度：收起 64px（图标栏）/ 展开 168px。固定 256px 时 7 个导航项只占到
          // y=530，下面整片是死的（实测）——窄屏下主区多回 192px。
          // 168px 按内容量出来：导航项要 pl-2(8) + 图标(16) + gap(10) + 最宽标签
          // 「记忆浏览器」(70) + pr-3(12) = 116px；品牌行要标记(28) + gap(10) +
          // 构造字标 w-18(72) = 110px；底部一排三个 44px 图标按钮 + 两个 gap =
          // 140px（内容区 168 - 24 = 144px）。152px 装不下这一排（140 > 128），
          // 底部控件会横向溢出。
          // 宽度读 --sidebar-w（由 Layout 按 collapsed 状态写在壳上）：
          // 记忆页底部选中条读同一个变量，避免两处宽度各写一份而错位
          // （旧实现选中条写死 md:left-64=256px，侧栏却是 64/208px）。
          className={cn(
            "hidden shrink-0 flex-col gap-5 border-r border-border bg-background-subtle py-5 transition-[width] duration-[var(--duration-base)] ease-[var(--ease-out)] md:flex md:sticky md:top-0 md:h-[100dvh] md:overflow-y-auto md:w-[var(--sidebar-w)]",
            // 展开态 px-3（不是 px-4）：168px 扣掉两侧 24px 后内容区 144px，
            // 导航项 116px、字标行 110.3px、底部三个 44px 按钮（140px）都装得下。
            collapsed ? "px-2" : "px-3",
          )}
        >
          <div className={cn("pb-1 pt-1", collapsed ? "flex justify-center" : "px-2")}>
            <BrandMark collapsed={collapsed} />
          </div>
          {navList(undefined, collapsed, "desktop")}
          <div
            className={cn(
              "mt-auto flex gap-1 border-t border-border pt-3",
              // 展开态内容区 144px：只装得下 3 个 44px 按钮（140px）。
              // 加了语言切换后是 4 个，必须允许换行，否则横向溢出。
              collapsed ? "flex-col items-center" : "flex-wrap items-center justify-between",
            )}
          >
            <ThemeButton dark={dark} toggle={toggle} />
            <LocaleButton collapsed={collapsed} />
            <SidebarControl
              icon={HelpCircle}
              label={t("产品引导")}
              onClick={openOnboarding}
            />
            <SidebarControl
              icon={collapsed ? PanelLeftOpen : PanelLeftClose}
              label={t(collapsed ? "展开侧栏" : "收起侧栏")}
              expanded={!collapsed}
              onClick={toggleSidebar}
            />
          </div>
        </nav>

        {/* 移动导航抽屉 */}
        <Sheet open={navOpen} onOpenChange={setNavOpen}>
          <SheetContent side="left" className="w-72 gap-0 p-0 sm:max-w-72">
            <SheetHeader className="border-b border-border pb-3">
              <SheetTitle className="sr-only">{t("Thinkback 记忆治理台")}</SheetTitle>
              <SheetDescription className="sr-only">{t("主导航")}</SheetDescription>
              <BrandMark />
            </SheetHeader>
            <nav aria-label={t("移动导航")} className="flex flex-col gap-4 overflow-y-auto p-3">
              {navList(() => setNavOpen(false), false, "mobile")}
            </nav>
            <div className="mt-auto flex items-center justify-between gap-1 border-t border-border px-3 py-2">
              {/* 抽屉里也只用图标：与桌面侧栏底部保持同一形态（带文字的行看着像
                  多了三个导航项，正是这次改掉的）。 */}
              <ThemeButton dark={dark} toggle={toggle} />
              <LocaleButton />
              <SidebarControl
                icon={HelpCircle}
                label={t("产品引导")}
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
