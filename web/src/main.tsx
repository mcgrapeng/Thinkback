import { StrictMode, Suspense, lazy, useEffect, useRef } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  createRootRoute,
  createRoute,
  createRouter,
  Outlet,
  RouterProvider,
  useRouterState,
} from "@tanstack/react-router";
import { Toaster } from "sonner";
import { MotionConfig } from "motion/react";
import { Layout } from "@/components/layout";
import { ErrorBoundary } from "@/components/error-boundary";
import { RouteError } from "@/lib/route-error";
import { TooltipProvider } from "@/components/ui/tooltip";
import { OverviewPage } from "@/pages/overview";
import { SkeletonLines } from "@/components/ui/skeleton";
import { parsePage, parseStatus, parseString, parseTab } from "@/lib/search-params";
// 副作用导入：初始化 i18next（语言来自 localStorage 或 navigator.language）并同步
// <html lang>。必须在任何组件渲染之前完成，否则首屏会先按中文渲染再跳变。
import "@/lib/i18n";
import { scrollKeyFor } from "@/lib/scroll-key";
import {
  MAX_RESTORE_ATTEMPTS,
  readScrollCache,
  targetScrollFor,
  tryRestore,
  writeScrollCache,
} from "@/lib/pop-scroll-restore";
import "@/index.css";

const TasksPage = lazy(() => import("@/pages/tasks").then((m) => ({ default: m.TasksPage })));
const MemoriesPage = lazy(() => import("@/pages/memories").then((m) => ({ default: m.MemoriesPage })));
const GovernPage = lazy(() => import("@/pages/govern").then((m) => ({ default: m.GovernPage })));
const AuditPage = lazy(() => import("@/pages/audit").then((m) => ({ default: m.AuditPage })));
const ConfigPage = lazy(() => import("@/pages/config").then((m) => ({ default: m.ConfigPage })));
const IntegrationPage = lazy(() => import("@/pages/integration").then((m) => ({ default: m.IntegrationPage })));
const GraphPage = lazy(() => import("@/pages/graph").then((m) => ({ default: m.GraphPage })));

function PageFallback() {
  return (
    <div aria-busy="true" className="space-y-4">
      <SkeletonLines count={3} />
      <div className="h-48 rounded-2xl bg-background-muted animate-shimmer" />
    </div>
  );
}

const rootRoute = createRootRoute({
  component: () => {
    // 路由切换后焦点移入主区（WCAG 2.4.3），页面 h1 自身承担标题朗读。
    //
    // 旧实现的 deps 是 []，只在 rootRoute 首次挂载跑一次 —— 客户端导航（点 Link）
    // 不会重新挂载 rootRoute，所以焦点从不移动，实测导航后 activeElement 停在
    // 刚点的 <a> 上（is main focused: False）。改为以 pathname 为 dep。
    //
    // 只看 pathname：search 变化（筛选 / 分页）是同页操作，不该抢焦点。
    //
    // 首次挂载不动焦点：实测一进页面 <main> 就带上 2px 焦点环（programmatic focus
    // 也命中 :focus-visible），且第一次 Tab 直接从第一个输入框开始 —— skip link
    // 要 Shift+Tab 15 次才到。只有「客户端导航」才移焦点。
    const pathname = useRouterState({ select: (s) => s.location.pathname });
    const isFirstRender = useRef(true);
    useEffect(() => {
      if (isFirstRender.current) {
        isFirstRender.current = false;
        return;
      }
      document.getElementById("main")?.focus({ preventScroll: true });
    }, [pathname]);
    return (
      <Layout>
        <Suspense fallback={<PageFallback />}>
          <Outlet />
        </Suspense>
      </Layout>
    );
  },
});

// ── search 参数契约 ────────────────────────────────────────────────
// 深链是外部输入。旧实现全无 validateSearch，useSearch 的结果被 `as { ... }`
// 硬断言：?page=0 会算出 offset=-50（后端 422），?status=BOGUS 会把 BOGUS 发给后端。
// 现在在路由层把不可信值收敛成合法值，越界/非法一律回落默认，不抛错。

const MEMORY_STATUSES = ["ALL", "ACTIVE", "SUPERSEDED", "DELETED", "SUPPRESSED"] as const;
const TASK_TABS = ["all", "running", "failed", "dead_letter"] as const;
const GOVERN_TABS = ["delete", "update", "rebuild"] as const;
// 「write」是前端聚合分面（后端 _AUDIT_ACTIONS 不接受它，传过去会 400）。
const AUDIT_ACTIONS = ["all", "write", "delete", "update", "rebuild", "list", "source"] as const;

const overviewRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/",
  component: OverviewPage,
});

const tasksRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/tasks",
  // page 进 URL：旧实现页码只在 state 里，刷新 / 分享链接就回到第 1 页（实测
  // 翻到第 2 页后 URL 仍是 ?tab=all）。
  // 声明为可选 —— 否则全仓库每个 `<Link to="/tasks">` 都要多写一个 page（概览页的
  // 「N items →」、治理台的 toast 跳转、侧栏导航），而它们本来就该是第 1 页。
  validateSearch: (
    raw: Record<string, unknown>,
  ): { tab: (typeof TASK_TABS)[number]; page?: number } => ({
    tab: parseTab(raw.tab, TASK_TABS, "all"),
    ...(raw.page === undefined ? {} : { page: parsePage(raw.page) }),
  }),
  component: TasksPage,
});

const memoriesRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/memories",
  validateSearch: (
    raw: Record<string, unknown>,
  ): {
    user_id: string;
    memory_scope_id: string;
    status: (typeof MEMORY_STATUSES)[number];
    page: number;
  } => ({
    user_id: parseString(raw.user_id),
    memory_scope_id: parseString(raw.memory_scope_id),
    status: parseStatus(raw.status, MEMORY_STATUSES, "ALL"),
    page: parsePage(raw.page),
  }),
  component: MemoriesPage,
});

const governRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/govern",
  validateSearch: (
    raw: Record<string, unknown>,
  ): { memory_id: string; user_id: string; tab: (typeof GOVERN_TABS)[number] } => ({
    memory_id: parseString(raw.memory_id),
    user_id: parseString(raw.user_id),
    tab: parseTab(raw.tab, GOVERN_TABS, "delete"),
  }),
  component: GovernPage,
});

const auditRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/audit",
  validateSearch: (raw: Record<string, unknown>): { action: (typeof AUDIT_ACTIONS)[number] } => ({
    action: parseStatus(raw.action, AUDIT_ACTIONS, "all"),
  }),
  component: AuditPage,
});

const configRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/config",
  validateSearch: (raw: Record<string, unknown>): { q: string } => ({
    q: parseString(raw.q),
  }),
  component: ConfigPage,
});

const integrationRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/integration",
  component: IntegrationPage,
});

// 记忆图谱：没有 search 参数（它是一张图，不是可筛列表）。
const graphRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/graph",
  component: GraphPage,
});

const routeTree = rootRoute.addChildren([
  overviewRoute,
  memoriesRoute,
  graphRoute,
  tasksRoute,
  governRoute,
  auditRoute,
  configRoute,
  integrationRoute,
]);
const router = createRouter({
  routeTree,
  // 页面组件抛错时路由级 CatchBoundary 先于全局 ErrorBoundary 接住。旧实现没指定
  // errorComponent，于是走 TanStack 默认的英文 "Something went wrong!"，且整个外壳
  // —— 侧栏 / 顶栏 / skip link —— 随错误一起消失、无重试按钮、root 只剩 2 个节点
  // （实测 7 种缺字段响应全部如此）。
  //
  // defaultErrorComponent 在 Match 里渲染（Match.js:39 / :113），所以它落在 Layout
  // 内部：导航仍可用，带重试与「回到总览」。
  defaultErrorComponent: ({ error, reset }) => (
    <RouteError error={error instanceof Error ? error : new Error(String(error))} reset={reset} />
  ),
  // View Transition 只给「换页面」，不给「同页改 search」。
  //
  // 旧实现 defaultViewTransition: true + 各页用 `navigate({replace: true})` 同步筛选
  // → 实测在筛选框打一个字就触发**整页 root 快照 cross-fade**（1 次
  // startViewTransition、18 帧 VT 动画），侧栏 / 顶栏 / 主区一起淡入淡出；
  // reduced-motion 下也不降级（::view-transition-* 不被 `*` 覆盖，见 index.css）。
  //
  // 现在：默认关，导航助手只在线路变化时开。
  defaultViewTransition: false,
  // 滚动位置恢复：默认是 false（router.d.ts:315）。
  //
  // 实测结论（Playwright，@tanstack/react-router 1.170.39）：
  //   ✅ 快照写入正确 —— pagehide 后 sessionStorage 有 {"/memories":{scrollY:1200}}
  //   ❌ 后退（POP）恢复未生效 —— go_back() 时 window.scrollTo 零调用，
  //      onRendered 的恢复分支在 POP 路径下不执行（_scroll.hash 被置 false）。
  //
  // 开启它仍然有价值：缓存正确写入，且 PUSH/REPLACE 路径的恢复可用。
  // POP 路径由下面的 popstate 监听补上（读同一份缓存）。
  scrollRestoration: true,
  // 滚动 key 的粒度：pathname + page（纯函数见 lib/scroll-key.ts，附单测）。
  getScrollRestorationKey: (location) => scrollKeyFor(location.pathname, location.search),
});

declare module "@tanstack/react-router" {
  interface Register {
    router: typeof router;
  }
}

// ── POP（后退 / 前进）滚动位置恢复 ────────────────────────────────
// router 的 scrollRestoration 不覆盖 POP（见上方注释），且它自己的快照也不可靠：
// `trackedScrollTargets` 只在真实 scroll 事件时填充（scroll-restoration.js:99），
// 而程序化滚动（scrollTo / scrollIntoView / 恢复本身）都不派发事件 —— 实测
// popstate 时缓存是 `{"\/memories":{}}`，空的。
//
// 所以自己维护一份：滚动时防抖写快照，popstate 时读回来恢复。
// 纯函数与判定在 lib/pop-scroll-restore.ts（有单测）。
if (typeof window !== "undefined") {
  const currentKey = () => {
    const location = router.latestLocation;
    return scrollKeyFor(location.pathname, location.search);
  };

  // 滚动时防抖写快照：150ms 内不再滚才写，避免每帧写 sessionStorage
  //
  // key 必须在 **scroll 事件发生时**捕获，不能在定时器触发时才求值：
  // 旧实现 `writeScrollCache(sessionStorage, currentKey(), ...)` 在 setTimeout
  // 回调里调 currentKey()，而回调触发时 location 已经是新页面了 —— 于是快照
  // 被写到新页面的 key 下，旧页面根本没被记下。
  // 实测：滚到 1500 后同一 tick 点导航链接 → 缓存里只有
  // {"/tasks":{scrollY:0}}，/memories 从未保存；后退时落到 5862（上次残留）。
  // 对照（等 400ms 再导航）→ 正确恢复 1500。
  let saveTimer: number | undefined;
  window.addEventListener(
    "scroll",
    () => {
      // 事件发生时就记住「这是哪个页面的滚动」
      const key = currentKey();
      const scrollX = window.scrollX;
      const scrollY = window.scrollY;
      window.clearTimeout(saveTimer);
      saveTimer = window.setTimeout(() => {
        writeScrollCache(sessionStorage, key, { scrollX, scrollY });
      }, 150);
    },
    { passive: true },
  );

  // popstate 之前的位置已经由上面的 scroll 监听写好了（用户是滚过去的）。
  // 只监听 popstate：PUSH / REPLACE 是主动导航，新页面应该从顶部开始。
  window.addEventListener("popstate", () => {
    // router 还没提交新 location，等它算完
    void router.load().then(() => {
      const target = targetScrollFor(readScrollCache(sessionStorage), currentKey());
      if (target === null) return;

      let attempt = 0;
      const run = () => {
        const maxScrollY = document.documentElement.scrollHeight - window.innerHeight;
        if (tryRestore(target, window.scrollTo.bind(window), Math.max(0, maxScrollY))) return;
        attempt += 1;
        if (attempt >= MAX_RESTORE_ATTEMPTS) return;
        // 递增退避：50 / 150 / 450ms
        window.setTimeout(run, 50 * 3 ** (attempt - 1));
      };
      // 等 React 提交完再滚，否则内容高度还是上一页的
      window.requestAnimationFrame(run);
    });
  });
}

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: 1, staleTime: 15_000 },
  },
});

// ── Service Worker 注册（离线外壳）────────────────────────────────
// 为什么：运维人员常在网络不稳的环境里（跳板机 / VPN 抖动）打开这个台子。
// 旧实现没有任何离线能力，离线刷新直接是浏览器的 ERR_INTERNET_DISCONNECTED
// 错误页 —— 连「上次看到的数据」都拿不到。
//
// 策略细节在 public/sw.js：外壳 stale-while-revalidate，API network-first
// 失败回退缓存（并加 X-Thinkback-Offline-Cache 头，前端据此说明「这是缓存」）。
//
// 只在生产构建注册：dev 下 SW 会缓存住旧模块，改代码却看不到变化，
// 是开发体验的灾难（Vite 官方文档也是这么建议的）。
if (import.meta.env.PROD && "serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    void navigator.serviceWorker.register("/sw.js").catch(() => {
      // 注册失败不该影响主流程：没有离线能力，但在线时一切正常。
    });
  });
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ErrorBoundary>
      <QueryClientProvider client={queryClient}>
        <TooltipProvider delayDuration={200}>
          {/* reducedMotion="user"：系统开了「减弱动态效果」时，Motion 只保留透明度变化、
              关闭位移 / 布局 / 弹簧动画 —— 与 index.css 的 reduced-motion 兜底同一直觉。 */}
          <MotionConfig reducedMotion="user">
            <RouterProvider router={router} />
            <Toaster richColors position="top-center" />
          </MotionConfig>
        </TooltipProvider>
      </QueryClientProvider>
    </ErrorBoundary>
  </StrictMode>,
);
