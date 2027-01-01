/** P2 记忆浏览器：多用户检索 + 状态筛选 + 详情抽屉（概要/来源反链/操作）。
 *
 * 来源反链是本页灵魂：L3 抽取记忆 → journal 原文对照，人工核验「有源」。
 * Editorial Premium 重做：hero KPI + editorial card 列表 + 分页器。
 */

import { useTranslation } from "react-i18next";
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearch } from "@tanstack/react-router";
import {
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
  Columns2,
  Search,
  SearchX,
} from "lucide-react";
import { useMemories, type MemoryFilters } from "@/api/queries";
import type { AdminMemoryItem } from "@/api/client";
import { PageHeader } from "@/components/page-header";
import { MEMORY_STATUS_ORDER } from "@/components/distribution-bars";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/empty-state";
import { Sheet, SheetContent } from "@/components/ui/sheet";
import { StatusBadge } from "@/components/status-badge";
import { StaleIndicator } from "@/components/stale-indicator";
import { useListKeyboardNavigation, LIST_ITEM_ATTR } from "@/lib/use-list-keyboard-nav";
import { useReturnFocus } from "@/lib/use-return-focus";
import { useIsMobile } from "@/lib/use-is-mobile";
import { pruneSelection, selectionCount } from "@/lib/selection";
import { shouldOpenOnClick } from "@/lib/click-intent";
import {
  prefersReducedMotion,
  scrollBehaviorFor,
  scrollTriggerFor,
  type ListState,
} from "@/lib/scroll-anchor";
import { MemoryDetail } from "@/components/memory-detail";
import { MemoryCompareSheet } from "@/components/memory-compare-sheet";
import { cn, formatTime } from "@/lib/utils";
import { useDocumentTitle } from "@/lib/document-title";

type StatusValue = "ALL" | "ACTIVE" | "SUPERSEDED" | "DELETED" | "SUPPRESSED";

// 筛选 chip 的圆点色从 MEMORY_STATUS_ORDER 派生，不再另写一份。
// 旧实现硬编码 success/neutral/warning/error，与总览分布条的 cat-1..4 完全不同 ——
// 同一维度（记忆状态）在两处颜色不同，读者无法从颜色反推含义；而且「已抑制」被
// 染成错误红 —— 已抑制不是错误，那会把一个正常的抑制动作读成故障。
// DESIGN.md §2「分类色六档（与状态色物理隔离）」：记忆状态属分类维度，用 cat-*。
const STATUS_CHIPS: Array<{ value: StatusValue; label: string; dot: string }> = [
  { value: "ALL", label: "全部", dot: "bg-foreground-soft" },
  ...MEMORY_STATUS_ORDER.map((s) => ({
    value: s.key as StatusValue,
    label: s.label,
    dot: s.bar,
  })),
];

const PAGE_SIZE = 50;

export function MemoriesPage() {
  const { t } = useTranslation();
  useDocumentTitle("记忆浏览器");
  const navigate = useNavigate({ from: "/memories" });
  // 桌面行与移动卡片是**同一批数据的两种排版**。以前两边都渲染、靠 CSS
  // 断点隐藏其中一份：50 条时 DOM 里躺着 100 行，其中 50 行 display:none ——
  // 实测占全部 DOM 的 43%（1853 → 1052）。隐藏的那份仍挂着 100 个 button，
  // 每次翻页 / 筛选都要重算两遍布局。
  //
  // 现在只渲染当前断点的那一份（govern 页已有同样的 useIsMobile 模式）。
  // 代价：跨越断点时换一次渲染 —— 那是视口变化，不是数据变化，频率极低。
  const isMobile = useIsMobile();
  // 类型由路由的 validateSearch 保证（见 main.tsx）：page ≥ 1，status 在白名单内。
  const search = useSearch({ from: "/memories" });
  // 输入框（受控，未应用）
  const [userIdInput, setUserIdInput] = useState(search.user_id);
  const [scopeInput, setScopeInput] = useState(search.memory_scope_id);
  // 已应用的筛选（唯一真源）。初值必须带上深链里的 user_id / scope：
  // 旧实现初值只有 `{ page: search.page }`，于是深链 ?user_id=u_8421 的**第一枪
  // 是不带 user_id 的全库读**（后端对全量读写审计），第二枪才带过滤。
  const [applied, setApplied] = useState<MemoryFilters & { status: StatusValue }>(() => ({
    user_id: search.user_id || undefined,
    memory_scope_id: search.memory_scope_id || undefined,
    status: search.status,
    page: search.page,
  }));
  const [selected, setSelected] = useState<AdminMemoryItem | null>(null);
  const [compareItems, setCompareItems] = useState<[AdminMemoryItem, AdminMemoryItem] | null>(null);
  const resultsRef = useRef<HTMLDivElement>(null);
  const lastListStateRef = useRef<ListState | null>(null);

  // 打开详情前的焦点元素：Radix 的 triggerRef 在「没用 SheetTrigger、靠受控
  // state 打开」时是空的，实测关闭后焦点回 BODY（焦点丢失）。自己记一份。
  const returnFocus = useReturnFocus();
  const openDetail = (item: AdminMemoryItem) => {
    returnFocus.remember();
    setSelected(item);
  };

  const trimmedUserId = userIdInput.trim() || undefined;
  const trimmedScope = scopeInput.trim() || undefined;

  // 文本输入 300ms debounce → 自动应用（page 回 1）
  useEffect(() => {
    const timer = setTimeout(() => {
      setApplied((prev) =>
        prev.user_id === trimmedUserId && prev.memory_scope_id === trimmedScope
          ? prev
          : { user_id: trimmedUserId, memory_scope_id: trimmedScope, status: prev.status, page: 1 },
      );
    }, 300);
    return () => clearTimeout(timer);
  }, [trimmedUserId, trimmedScope]);

  // 同步筛选 → URL（可分享、可深链）。
  //
  // 两个实测缺陷：
  //   1. resetScroll: false 是必须的 —— 开了 scrollRestoration 之后 router 的
  //      onRendered 默认 scrollTo({top:0})，打字时页面自己滚到顶（900 → 0）。
  //   2. 旧实现无条件 navigate：深链 ?page=2 会被改写成 page=1（因为 applied 初值
  //      只有 page，且 status effect 在 mount 时就把 page 夹回 1）。现在只在值真的
  //      变了才发。
  const urlSearch = useMemo(
    () => ({
      user_id: applied.user_id ?? "",
      memory_scope_id: applied.memory_scope_id ?? "",
      status: applied.status,
      page: applied.page,
    }),
    [applied.user_id, applied.memory_scope_id, applied.status, applied.page],
  );
  const lastUrlRef = useRef<typeof urlSearch | null>(null);
  useEffect(() => {
    const last = lastUrlRef.current;
    if (
      last &&
      last.user_id === urlSearch.user_id &&
      last.memory_scope_id === urlSearch.memory_scope_id &&
      last.status === urlSearch.status &&
      last.page === urlSearch.page
    ) {
      return;
    }
    // 翻页 / 切状态 → push（产生历史条目）：旧实现一律 replace，用户翻到
    // 第 3 页按后退会直接离开记忆页而不是回到第 2 页（实测：page1→2→3 后
    // history.length 不变，后退直接回 /）。
    //
    // 筛选文本变化 → replace：打字是连续动作，每敲一个字符塞一条历史条目会
    // 让后退键变得没法用（要按十几次才能退出）。
    const onlyPageChanged =
      last !== null &&
      last.user_id === urlSearch.user_id &&
      last.memory_scope_id === urlSearch.memory_scope_id &&
      last.status === urlSearch.status &&
      last.page !== urlSearch.page;
    const onlyStatusChanged =
      last !== null &&
      last.user_id === urlSearch.user_id &&
      last.memory_scope_id === urlSearch.memory_scope_id &&
      last.status !== urlSearch.status;
    const push = onlyPageChanged || onlyStatusChanged;
    lastUrlRef.current = urlSearch;
    void navigate({ search: urlSearch, replace: !push, resetScroll: false });
  }, [urlSearch, navigate]);

  const { data, isPending, isError, isFetching, error, refetch, dataUpdatedAt } = useMemories({
    ...applied,
    statuses: applied.status === "ALL" ? undefined : applied.status,
  });

  // 选择集存的是稳定 memory_id（不是行下标）。旧实现用 String(i) 当 key：
  // 选中第 1 页 row0/row1 → 翻页 → 「对比」实际比对第 2 页的 row0/row1，无任何警告。
  // 这里在数据变更后剔除已不存在的 ID，跨页选择不可能残留。
  const itemIds = useMemo(() => (data?.items ?? []).map((m) => m.memory_id), [data]);

  // 键盘导航只在「焦点确实位于列表项上」时接管（opt-in）。
  // 旧实现无条件监听 window keydown：焦点在「下一页」按钮上按 Space 不激活，
  // 按 ArrowUp/ArrowDown 页面不滚动（WCAG 2.1.1）。
  //
  // ids 必须传：hook 与页面共用同一份 memory_id 空间。旧实现 hook 用
  // `String(index)` 而页面用 memory_id，两套 key —— 按 x 后底栏显示「2 条已选」
  // 但两个 checkbox 都是 aria-checked=false、点「对比」无任何反应（实测）。
  const { selectedIndex, setSelectedIndex, selectedIds, setSelectedIds, clearSelection } =
    useListKeyboardNavigation(itemIds.length, { enabled: true, ids: itemIds });

  // 高亮索引跟着数据行数夹回合法范围：翻到末页后行数变少，旧索引会越界
  // （旧实现不夹，于是高亮指向不存在的行）。
  useEffect(() => {
    if (itemIds.length === 0 || selectedIndex < itemIds.length) return;
    setSelectedIndex(itemIds.length - 1);
  }, [selectedIndex, itemIds.length, setSelectedIndex]);

  useEffect(() => {
    setSelectedIds((prev) => {
      const next = pruneSelection(prev, itemIds);
      return next.size === prev.size ? prev : next;
    });
  }, [itemIds, setSelectedIds]);

  const selectableCount = selectionCount(itemIds.length);
  const selectAll = () => setSelectedIds(new Set(itemIds));

  // 选中条出现时给 main 加底部内边距（CSS 按 data 属性生效，见 index.css）。
  // 旧实现底栏直接盖住分页按钮（600px 高时压住「下一页」1px，实测）。
  useEffect(() => {
    const main = document.getElementById("main");
    if (!main) return;
    if (selectedIds.size > 0) main.setAttribute("data-has-selection-bar", "true");
    else main.removeAttribute("data-has-selection-bar");
    return () => main.removeAttribute("data-has-selection-bar");
  }, [selectedIds.size]);

  // 筛选 / 分页 / 状态变化 → 滚到结果顶部。
  //
  // 三个旧缺陷（判定逻辑抽到 lib/scroll-anchor.ts 便于单测）：
  //   1. 落点贴着视口最上沿，筛选区被推出视口 → 容器加 scroll-mt-*
  //   2. behavior:"smooth" 不受 CSS 的 prefers-reduced-motion 约束 → 按 matchMedia 决定
  //   3. 筛选框打字也触发滚动（打字时页面自己跑掉）→ 只在分页/状态变化时滚
  useEffect(() => {
    if (!data) return;
    const next: ListState = {
      userId: applied.user_id ?? "",
      scope: applied.memory_scope_id ?? "",
      status: applied.status,
      page: applied.page,
    };
    const trigger = scrollTriggerFor(lastListStateRef.current, next);
    lastListStateRef.current = next;
    if (trigger === null) return;
    resultsRef.current?.scrollIntoView({
      behavior: scrollBehaviorFor(prefersReducedMotion()),
      block: "start",
    });
  }, [data, applied.user_id, applied.memory_scope_id, applied.page, applied.status]);

  const applyFilters = () => {
    setApplied((prev) => ({
      user_id: trimmedUserId,
      memory_scope_id: trimmedScope,
      status: prev.status,
      page: 1,
    }));
  };

  const clearFilters = () => {
    setUserIdInput("");
    setScopeInput("");
    setApplied({ user_id: undefined, memory_scope_id: undefined, status: "ALL", page: 1 });
  };

  const hasActiveFilter =
    userIdInput.trim() !== "" || scopeInput.trim() !== "" || applied.status !== "ALL";

  const totalPages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;

  // 越界页码夹回末页（?page=999 旧实现直接发出 offset=49900，拿回空列表且
  // 没有任何解释）。
  useEffect(() => {
    if (!data) return;
    if (applied.page <= totalPages) return;
    setApplied((prev) => ({ ...prev, page: totalPages }));
  }, [data, applied.page, totalPages]);

  // 行主体现在是真 <button>：Enter / Space 由原生激活，不需要自写 keydown。
  // 旧实现是 <li onKeyDown> + tabIndex={0}（无 role），读屏当普通 listitem；
  // 后来改成 role="button" 又被 axe 判 list + nested-interactive（<ul> 不允许
  // role=button 的直接子元素，且行内还嵌着 checkbox）。
  // 现在：<li> 是纯列表项，可点区域是真 button，与 checkbox 是兄弟。

  return (
    <div className="space-y-6">
      <PageHeader
        title="记忆浏览器"
        // 旧实现把 total 写进描述（「8,247 memories · indexed for retrieval」），而
        // 紧跟其后的 hero 就是同一个 8,247 —— 同一屏出现两次同一个事实。
        description="本地索引多用户视图 · 点击行查看详情与来源反链"
      />

      {/* HERO: 总数大字 + 搜索 + 状态 chip */}
      <section className="animate-editorial-fade-up">
        <p className="section-label mb-3">{t("INDEXED MEMORIES · 索引记忆总数")}</p>
        <p className="text-display-md text-foreground-intense tabular-nums">
          {(data?.total ?? 0).toLocaleString()}
        </p>
      </section>

      <div className="editorial-rule" />

      {/* 搜索 + 状态 chip 区 */}
      <section className="space-y-4 animate-editorial-fade-up" style={{ animationDelay: "80ms" }}>
        <form
          // 旧实现 sm:flex-row：768/820px 下两个输入框各只剩 94/120px 宽，
          // 扣掉 pl-11 后文本区只有 36/62px —— placeholder「用户 ID / 记忆 ID / scope...」
          // 被截断（实测）。改成 lg 才并排。
          className="flex flex-col gap-3 lg:flex-row lg:items-center"
          onSubmit={(event) => {
            event.preventDefault();
            applyFilters();
          }}
        >
          <label className="sr-only" htmlFor="filter-user">
            {t("用户 ID")}
          </label>
          <div className="relative flex-1">
            <Search
              aria-hidden="true"
              className="pointer-events-none absolute left-4 top-1/2 size-4 -translate-y-1/2 text-foreground-muted"
            />
            <Input
              id="filter-user"
              className="pl-11 h-11 rounded-xl"
              // placeholder 旧实现写「用户 ID / 记忆 ID / scope...」，但这一框只
              // 作为 user_id 发给后端（实测：输入 memory-0007-… → 请求
              // /admin/api/memories?user_id=memory-0007-… → 0 行）。后端
              // admin_list_memories 没有 memory_id 参数，写着「记忆 ID」是假承诺。
              // 改成与实际能力一致。
              placeholder={t("用户 ID")}
              value={userIdInput}
              onChange={(event) => setUserIdInput(event.target.value)}
            />
          </div>
          <label className="sr-only" htmlFor="filter-scope">
            {t("范围")}
          </label>
          <div className="relative flex-1">
            <Search
              aria-hidden="true"
              className="pointer-events-none absolute left-4 top-1/2 size-4 -translate-y-1/2 text-foreground-muted"
            />
            <Input
              id="filter-scope"
              className="pl-11 h-11 rounded-xl"
              placeholder={t("范围（默认全部）")}
              value={scopeInput}
              onChange={(event) => setScopeInput(event.target.value)}
            />
          </div>
          <Button type="submit" className="lg:w-28">
            <Search aria-hidden="true" /> {t("检索")}
          </Button>
          <button
            type="button"
            onClick={() => window.dispatchEvent(new CustomEvent("open-command-palette"))}
            className="hidden md:flex items-center gap-1.5 rounded-xl border border-border-strong bg-background px-3 h-11 text-xs text-foreground-muted hover:bg-background-muted transition-colors"
          >
            <span>Quick switch</span>
            <kbd className="rounded-md bg-background-muted px-1.5 py-0.5 font-mono text-xs">⌘K</kbd>
          </button>
        </form>

        {/* 数据新鲜度 + 手动刷新。
            旧实现记忆页既没有轮询也没有刷新按钮，用户看着一份可能已经过期的
            列表而毫无察觉（实测：治理页提交删除后 /admin/api/memories 请求
            计数不变，staleTime 15s 内回去拿到旧数据）。 */}
        <div className="flex items-center justify-end gap-3">
          <StaleIndicator updatedAt={dataUpdatedAt} prefix="上次同步" />
          <Button variant="outline" size="sm" onClick={() => void refetch()}>
            {t("刷新")}
          </Button>
        </div>

        {/* 筛选 chip 组：一组互斥开关，用 group + pressed（不是 tab 语义）。
            旧实现三页都声称标签页语义，但没有 aria-controls、没有 roving tabindex、
            没有 tabpanel（实测 tabindex 全 null、方向键不动）—— 读屏把它当标签页，
            键盘要 Tab 5 次才能过一遍。筛选不是「同一内容的不同视图」，group + pressed
            语义才对，且不需要 tabpanel。 */}
        <div
          className="flex flex-wrap items-center gap-2 sm:gap-3"
          role="group"
          aria-label={t("记忆状态筛选")}
        >
          <p className="section-label label-latin mr-2" aria-hidden="true">
            STATUS
          </p>
          {STATUS_CHIPS.map((chip) => {
            const active = applied.status === chip.value;
            return (
              <button
                key={chip.value}
                type="button"
                aria-pressed={active}
                onClick={() =>
                  setApplied((prev) =>
                    prev.status === chip.value
                      ? prev
                      : { ...prev, status: chip.value, page: 1 },
                  )
                }
                className={cn(
                  "relative flex min-h-11 items-center gap-1.5 rounded-xl border px-4 text-sm font-medium transition-colors",
                  active
                    ? "border-foreground-intense text-foreground-intense bg-background"
                    // border-border-strong 而不是 border-border：--border（#ebe7df on
                    // #fdfcf8 = 1.20:1）只负责层级分隔，可交互部件边界需 ≥3:1
                    // （WCAG 1.4.11）。三页筛选 chip 同修，见 data-viz-contrast.test.ts。
                    : "border-border-strong text-foreground-muted hover:text-foreground-emphasis hover:bg-background-muted",
                  active && "shadow-[inset_0_-1px_0_0_var(--foreground-intense)]",
                )}
              >
                <span className={cn("size-1.5 rounded-full", chip.dot)} aria-hidden="true" />
                {t(chip.label)}
              </button>
            );
          })}
          {hasActiveFilter ? (
            <button
              type="button"
              onClick={clearFilters}
              // 触达下限：旧实现是纯文字按钮（实测高约 16px），触屏基本点不中。
              // 文字保留 text-xs 的视觉密度，命中区用 inline-flex + min-h-11 撑开 ——
              // 与同页「清除」按钮同规格（memories.tsx 的筛选清除按钮）。
              className="inline-flex min-h-11 items-center rounded-lg px-2 text-xs text-foreground-muted underline-offset-2 hover:underline"
            >
              {t("清空")}
            </button>
          ) : null}
        </div>
      </section>

      <div className="editorial-rule" />

      {isError ? (
        <EmptyState
          variant="error"
          icon={AlertTriangle}
          title={t("无法加载记忆列表")}
          description={t("请确认后端服务可达、且在内网可访问。")}
          detail={error instanceof Error ? error.message.slice(0, 240) : undefined}
          action={{ label: t("重试"), onClick: () => void refetch() }}
        />
      ) : null}

      {isPending && !data ? (
        <div aria-busy="true" className="space-y-2">
          {Array.from({ length: 5 }).map((_, index) => (
            <Skeleton key={index} className="h-24 rounded-2xl" />
          ))}
        </div>
      ) : null}

      {/* 读屏播报区：只播报计数，不把整份列表塞进 aria-live。
          旧实现把 aria-live="polite" 放在列表容器上，50 行记忆正文全在播报区里，
          每次数据变化读屏会朗读整份列表。 */}
      <p className="sr-only" aria-live="polite">
        {data
          ? t("已加载 {{count}} 条记忆，共 {{total}} 条", {
              count: data.items.length,
              total: data.total,
            })
          : ""}
      </p>

      {/* 行主体的动作提示（F9）：行主 button 的可访问名是它内部的内容（记忆正文 /
          用户 / scope / 状态），动作语义挂在这里的描述上。
          不用 aria-label：那会整体覆盖内部文本，读屏只读标签。 */}
      <p id="memory-row-hint" className="sr-only">
        {t("按回车或空格打开详情")}
      </p>

      <div ref={resultsRef} aria-busy={isFetching} className="scroll-mt-[calc(var(--header-h)+1rem)] md:scroll-mt-6">
        {data && data.items.length === 0 ? (
          <EmptyState
            icon={SearchX}
            title={hasActiveFilter ? t("没有匹配的记忆") : t("还没有记忆")}
            description={
              hasActiveFilter
                ? t("试试放宽筛选条件，或用「清空」回到全量视图。")
                : t("记忆会在对话抽取后出现在这里。")
            }
            action={hasActiveFilter ? { label: t("清空筛选"), onClick: clearFilters } : undefined}
          />
        ) : null}
        {data && data.items.length > 0 ? (
          <>
            {/* 键盘提示。
                这个列表有 50 行，每行一个 checkbox + 一个行按钮 —— 按 Tab 逐个走
                需要 100+ 次 Tab。实测可聚焦元素：memories 122 / tasks 160 / audit 164。
                这不是缺陷（表格模式本来就是这样），但用户不知道有更快的路。
                现在把 J / K / X / Enter 明确写出来，并用 aria-describedby 关联到
                列表，读屏用户也能知道有键盘通道。 */}
            <p
              id="memories-keyboard-hint"
              className="mb-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-body text-foreground-muted"
            >
              <span>{t("键盘：")}</span>
              <span className="flex items-center gap-1">
                <kbd className="rounded-md border border-border bg-background-muted px-1.5 py-0.5 font-mono text-xs">J</kbd>
                <kbd className="rounded-md border border-border bg-background-muted px-1.5 py-0.5 font-mono text-xs">K</kbd>
                {t("移动")}
              </span>
              <span className="flex items-center gap-1">
                <kbd className="rounded-md border border-border bg-background-muted px-1.5 py-0.5 font-mono text-xs">X</kbd>
                {t("选中")}
              </span>
              <span className="flex items-center gap-1">
                <kbd className="rounded-md border border-border bg-background-muted px-1.5 py-0.5 font-mono text-xs">Enter</kbd>
                {t("打开详情")}
              </span>
            </p>
            {/* 桌面：editorial card 列表。
                行不再逐条 stagger：实测翻页 / 筛选后最后一行 775-785ms 不可见
                （400ms delay + 640ms duration），首行 374-382ms —— 50 行时底部整片
                空白近 0.8s。入场动画只留给路由切换（main.tsx 的 View Transition）。

                只在桌面断点渲染 —— 以前移动那份也一并渲染、靠 CSS 断点藏起来：
                50 条时 DOM 里躺着 100 行，其中 50 行 display:none，占全部 DOM 的
                43%（实测 1853 → 1052），且那 50 行各挂 2 个 button，翻页/筛选
                时布局算两遍。 */}
            {!isMobile && (
            <ul
              aria-describedby="memories-keyboard-hint"
              className="divide-y divide-border-muted border-t border-b border-border-muted"
            >
              {data.items.map((memory, i) => {
                const isSelected = selectedIds.has(memory.memory_id);
                const isFocused = selectedIndex === i;
                return (
                  // <li> 保持纯列表项：不挂 role="button"、不挂 tabIndex。
                  // 实测挂上后 axe 报两条 serious：list（<ul> 直接子元素不允许
                  // role=button）+ nested-interactive（可交互元素不能嵌套）。
                  // 行的可点击区域由内部的真 <button> 承担，checkbox 与它是兄弟。
                  <li
                    key={memory.memory_id}
                    {...{ [LIST_ITEM_ATTR]: "true" }}
                    /* 可观测钩子：选中态与键盘焦点态以前只能从 class 里猜
                       （border-info / border-foreground-intense），渲染层测试
                       无法稳定断言。data-* 是无副作用的显式标记。 */
                    data-selected={isSelected ? "true" : "false"}
                    data-focused={isFocused ? "true" : "false"}
                    className={cn(
                      "group row-hover-warm border-l-2 pl-4 -ml-4 pr-2 py-5 transition-colors",
                      isSelected
                        ? "border-info bg-info-soft/20"
                        : isFocused
                          ? "border-foreground-intense"
                          : "border-transparent",
                    )}
                  >
                    <div className="flex items-start gap-3">
                      {/* 旧实现是 10×16px 的文字 checkbox：点它右侧 6px 就开抽屉
                          （实测 nearMiss）。用 min-h/min-w 扩到 44px 热区，负 margin
                          抵消占位。 */}
                      <button
                        type="button"
                        role="checkbox"
                        aria-checked={isSelected}
                        aria-label={t("选择记忆 {{id}} 以便对比", { id: memory.memory_id })}
                        className="touch-target inline-flex size-11 shrink-0 cursor-pointer select-none items-center justify-center text-xs text-foreground-soft hover:text-info focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
                        onClick={() =>
                          setSelectedIds((prev) => {
                            const next = new Set(prev);
                            if (next.has(memory.memory_id)) next.delete(memory.memory_id);
                            else next.add(memory.memory_id);
                            return next;
                          })
                        }
                      >
                        <span aria-hidden="true">{isSelected ? "☑" : "☐"}</span>
                      </button>
                      {/* 行主体是真 <button>：点击 / Enter / Space 都打开详情。
                          拖选文字不是「打开详情」——旧实现只要 mouseup 在行内就开抽屉，
                          选中一段文本准备复制时抽屉直接盖上来（实测 selection 有内容
                          且 drawer 打开）。右键 / ⌘-click 同理。 */}
                      <button
                        type="button"
                        // 不用 aria-label：它会整体覆盖内部文本，读屏只读「打开记忆
                        // mem_001」，而 button 内部有记忆正文 / 用户 / scope / 状态 /
                        // 分类共 9 项 —— 治理台最该被读到的内容恰好读不到。
                        // 改用 aria-describedby：可访问名仍是内容，动作提示挂在描述上。
                        aria-describedby="memory-row-hint"
                        // select-text：<button> 的 UA 默认是 user-select: none，
                        // 不加就把「拖选记忆正文去复制」这个能力弄丢了（实测拖选拿不到
                        // 选区）。配上 shouldOpenOnClick，拖选仍然不会开抽屉。
                        className="flex min-w-0 flex-1 cursor-pointer select-text flex-col text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
                        onClick={(e) => {
                          if (!shouldOpenOnClick(e)) return;
                          openDetail(memory);
                        }}
                      >
                      <span className="flex w-full items-baseline gap-3 mb-2">
                        <span className="section-label label-latin">
                          MEMORY · {memory.memory_id.slice(-3)}
                        </span>
                        <span className="font-mono text-xs text-foreground-soft">
                          {memory.last_recalled_at
                            ? formatTime(memory.last_recalled_at)
                            : t("从未召回")}
                        </span>
                        <span className="ml-auto text-sm text-foreground-muted tabular-nums">
                          {t("召回")}{" "}
                          <strong className="font-semibold text-foreground-intense">
                            {memory.recall_count}×
                          </strong>
                        </span>
                      </span>
                      {/* 正文 15px（text-body）：旧实现 text-lg(18px)，50 条列表正文全部
                          超出 DESIGN.md §3 的正文档，且与 15px 的元信息行、页头描述
                          形成三档近距离混排。 */}
                      <span className="block text-body leading-snug text-foreground-intense mb-2 line-clamp-2">
                        {memory.memory_text}
                      </span>
                      <span className="flex w-full flex-wrap items-center gap-3 text-body text-foreground-muted">
                        <span className="font-mono">{memory.user_id}</span>
                        <span aria-hidden="true">·</span>
                        <span>{memory.memory_scope_id}</span>
                        {memory.conflict_slot ? (
                          <>
                            <span aria-hidden="true">·</span>
                            <span>{memory.conflict_slot}</span>
                          </>
                        ) : null}
                        <StatusBadge status={memory.memory_status} />
                        <Badge variant="neutral">{memory.data_classification}</Badge>
                      </span>
                      </button>
                    </div>
                  </li>
                );
              })}
            </ul>
            )}

            {/* 移动卡片（触达 ≥44px）。
                旧实现移动卡片里没有 checkbox —— 触屏用户无法选择 / 对比，而键盘
                hook 仍 enabled: true，按 x 会出幽灵选择（实测 checkbox 与 row 全部
                vis=false）。这里补上真 checkbox。

                只在移动断点渲染（理由同上：桌面那份不重复渲染）。 */}
            {isMobile && (
            <div className="space-y-2">
              {data.items.map((item) => {
                const isSelected = selectedIds.has(item.memory_id);
                return (
                  // data-list-item：与桌面行同口径。移动卡片也是「一条记忆」，
                  // 渲染层测试与焦点归还要能认出它（桌面行有、卡片没有时，
                  // 同一份逻辑在两个断点下表现不同 —— 抽屉关闭后焦点回不去）。
                  <Card
                    key={item.memory_id}
                    {...{ [LIST_ITEM_ATTR]: "true" }}
                    data-selected={isSelected ? "true" : "false"}
                    className="border-border-muted"
                  >
                    <CardContent className="flex items-start gap-1 p-4">
                      <button
                        type="button"
                        role="checkbox"
                        aria-checked={isSelected}
                        aria-label={t("选择记忆 {{id}} 以便对比", { id: item.memory_id })}
                        className="touch-target inline-flex size-11 shrink-0 items-center justify-center text-xs text-foreground-soft hover:text-info focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
                        onClick={() =>
                          setSelectedIds((prev) => {
                            const next = new Set(prev);
                            if (next.has(item.memory_id)) next.delete(item.memory_id);
                            else next.add(item.memory_id);
                            return next;
                          })
                        }
                      >
                        <span aria-hidden="true">{isSelected ? "☑" : "☐"}</span>
                      </button>
                      <button
                        type="button"
                        // 与桌面行同口径：可访问名是内部内容，动作语义挂在描述上。
                        aria-describedby="memory-row-hint"
                        className="flex min-h-11 w-full flex-col gap-1 text-left"
                        onClick={() => openDetail(item)}
                      >
                        <span className="flex items-center justify-between gap-2">
                          <span className="text-sm text-foreground-emphasis line-clamp-2">{item.memory_text}</span>
                          <StatusBadge status={item.memory_status} />
                        </span>
                        <span className="flex flex-wrap gap-2 text-body text-foreground-muted">
                          {/* user_id（F10）：旧实现移动卡没有这个字段，触屏用户看不到
                              这条记忆属于谁 —— 2026-09 报告 F1 认定的 P0，桌面修了，
                              移动端漏了。 */}
                          <span className="font-mono">{item.user_id}</span>
                          <span aria-hidden="true">·</span>
                          <span>{item.conflict_slot ?? t("无槽位")}</span>
                          <span aria-hidden="true">·</span>
                          <span>{formatTime(item.valid_at)}</span>
                          <span aria-hidden="true">·</span>
                          <span className="font-mono tabular-nums">{item.recall_count}×</span>
                        </span>
                      </button>
                    </CardContent>
                  </Card>
                );
              })}
            </div>
            )}

            {/* 分页器。flex-wrap：200% 根字号下（390px 视口 → 有效宽度不足）
                「第 1 / 5 页 · 共 250 条」+ 两个 44px 按钮排不开，整页横向溢出
                （实测 scrollWidth 438 > 390）。允许换行即可。 */}
            <nav
              className="flex flex-wrap items-center justify-between gap-2 pt-4"
              aria-label={t("分页")}
            >
              <p className="flex items-center gap-2 text-sm tabular-nums text-foreground-muted">
                {isFetching ? (
                  <Skeleton aria-hidden="true" className="h-3.5 w-3.5 rounded-sm" />
                ) : null}
                {totalPages > 1
                  ? t("第 {{page}} / {{pages}} 页 · 共 {{total}} 条", {
                      page: applied.page,
                      pages: totalPages,
                      total: data.total.toLocaleString(),
                    })
                  : t("共 {{total}} 条", { total: data.total.toLocaleString() })}
              </p>
              {totalPages > 1 ? (
                <div className="flex gap-2">
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={applied.page <= 1}
                    onClick={() => setApplied((prev) => ({ ...prev, page: prev.page - 1 }))}
                  >
                    <ChevronLeft aria-hidden="true" /> {t("上一页")}
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={applied.page >= totalPages}
                    onClick={() => setApplied((prev) => ({ ...prev, page: prev.page + 1 }))}
                  >
                    {t("下一页")} <ChevronRight aria-hidden="true" />
                  </Button>
                </div>
              ) : null}
            </nav>
          </>
        ) : null}
      </div>

      <Sheet
        open={selected !== null}
        onOpenChange={(open) => {
          if (open) return;
          setSelected(null);
          // Radix 的 triggerRef 在「靠受控 state 打开、没用 SheetTrigger」时是空的，
          // 实测关闭后焦点回 BODY。自己恢复到打开前的元素。
          returnFocus.restore();
        }}
      >
        <SheetContent className="p-0">
          {selected ? <MemoryDetail memory={selected} /> : null}
        </SheetContent>
      </Sheet>

      {/* 底部操作条：多选时显示。
          旧实现是 `fixed left-0 right-0 z-40` 全宽：实测盖住侧栏底部「重新打开引导」
          「切换深色」两个按钮（probe 命中 DIV），600px 高时压住「下一页」1px。
          桌面让出侧栏宽度，并在 main 上补 pb。
          左偏移读 --sidebar-w（与侧栏本体同一个变量）：旧实现写死 `md:left-64`
          （256px），而侧栏实际是 64px（收起）/ 208px（展开）—— 收起时选中条
          左缘比主区左缘右移 192px（实测 overhang=192），展开时反向盖住侧栏 48px。 */}
      {selectedIds.size > 0 ? (
        <div className="fixed bottom-0 left-0 right-0 z-40 flex items-center justify-between border-t border-border bg-background/95 px-6 py-3 backdrop-blur-sm md:left-[var(--sidebar-w)]">
          <div className="flex items-center gap-3 text-sm text-foreground-muted">
            <span className="font-mono tabular-nums text-foreground-emphasis">
              {selectedIds.size}
            </span>
            {t("条已选")}
            <button
              type="button"
              onClick={clearSelection}
              className="min-h-11 px-2 text-xs text-foreground-soft hover:text-foreground-emphasis underline-offset-2 hover:underline"
            >
              {t("清除")}
            </button>
          </div>
          <div className="flex items-center gap-2">
            {selectedIds.size === 2 ? (
              <Button
                variant="default"
                size="sm"
                onClick={() => {
                  // 按当前页顺序解析，保留用户的选择次序而不是 Set 的插入次序
                  const items = (data?.items ?? []).filter((m) =>
                    selectedIds.has(m.memory_id),
                  );
                  if (items.length === 2) setCompareItems([items[0]!, items[1]!]);
                }}
              >
                <Columns2 aria-hidden="true" className="size-3.5" /> {t("对比")}
              </Button>
            ) : null}
            {selectedIds.size > 2 ? (
              <span className="text-body text-foreground-muted">{t("请选择恰好 2 条以对比")}</span>
            ) : null}
            <Button
              variant="outline"
              size="sm"
              onClick={selectAll}
              disabled={selectableCount === 0 || selectedIds.size === selectableCount}
            >
              {t("全选")}
            </Button>
          </div>
        </div>
      ) : null}

      <MemoryCompareSheet items={compareItems} onClose={() => setCompareItems(null)} />
    </div>
  );
}
