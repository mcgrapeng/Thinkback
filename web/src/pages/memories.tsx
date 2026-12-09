/** P2 记忆浏览器:多用户检索 + 状态筛选 + 详情抽屉(概要/来源反链/操作)。
 *
 * 来源反链是本页灵魂:L3 抽取记忆 → journal 原文对照,人工核验「有源」。
 * Editorial Premium 重做:hero KPI + editorial card 列表 + 分页器。
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearch } from "@tanstack/react-router";
import type * as React from "react";
import {
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
  Columns2,
  Loader2,
  Search,
} from "lucide-react";
import { useMemories, type MemoryFilters } from "@/api/queries";
import type { AdminMemoryItem } from "@/api/client";
import { PageHeader } from "@/components/page-header";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/empty-state";
import { Sheet, SheetContent } from "@/components/ui/sheet";
import { StatusBadge } from "@/components/status-badge";
import { useListKeyboardNavigation, LIST_ITEM_ATTR } from "@/lib/use-list-keyboard-nav";
import { pruneSelection, selectionCount } from "@/lib/selection";
import {
  prefersReducedMotion,
  scrollBehaviorFor,
  scrollTriggerFor,
  type ListState,
} from "@/lib/scroll-anchor";
import { MemoryDetail } from "@/components/memory-detail";
import { cn, formatTime } from "@/lib/utils";

type StatusValue = "ALL" | "ACTIVE" | "SUPERSEDED" | "DELETED" | "SUPPRESSED";

const STATUS_CHIPS: Array<{ value: StatusValue; label: string; dot: string }> = [
  { value: "ALL", label: "全部", dot: "bg-foreground-soft" },
  { value: "ACTIVE", label: "有效", dot: "bg-success" },
  { value: "SUPERSEDED", label: "已取代", dot: "bg-neutral" },
  { value: "DELETED", label: "已删除", dot: "bg-warning" },
  { value: "SUPPRESSED", label: "已抑制", dot: "bg-error" },
];

const PAGE_SIZE = 50;

export function MemoriesPage() {
  const navigate = useNavigate({ from: "/memories" });
  // 类型由路由的 validateSearch 保证（见 main.tsx）：page ≥ 1，status 在白名单内。
  const search = useSearch({ from: "/memories" });
  const [userIdInput, setUserIdInput] = useState(search.user_id);
  const [scopeInput, setScopeInput] = useState(search.memory_scope_id);
  const [statusInput, setStatusInput] = useState<StatusValue>(search.status);
  const [applied, setApplied] = useState<MemoryFilters>({ page: search.page });
  const [selected, setSelected] = useState<AdminMemoryItem | null>(null);
  const [compareItems, setCompareItems] = useState<[AdminMemoryItem, AdminMemoryItem] | null>(null);
  const resultsRef = useRef<HTMLDivElement>(null);
  const lastListStateRef = useRef<ListState | null>(null);

  // 键盘 Enter 在 selectedIndex 打开详情。
  // 旧实现的 deps 只有 [selectedIndex]，却读 data —— 翻页后 data 换了但闭包没换，
  // Enter 打开的是上一页的那一行（实测：page2 按 Enter 打开 PAGE1-ROW1）。
  // 用 ref 镜像 data.items，handler 不再依赖 data / selectedIndex。
  const itemsRef = useRef<AdminMemoryItem[]>([]);
  const selectedIndexRef = useRef(0);
  const setSelectedRef = useRef(setSelected);
  setSelectedRef.current = setSelected;

  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (
        !target ||
        target.tagName === "INPUT" ||
        target.tagName === "TEXTAREA" ||
        target.tagName === "SELECT" ||
        target.isContentEditable
      )
        return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      // 只在焦点位于列表项上时接管 Enter（行自身 onKeyDown 已处理，
      // 这里覆盖的是「焦点在行外但有高亮项」的场景）。
      if (!target.closest?.(`[${LIST_ITEM_ATTR}]`)) return;
      const item = itemsRef.current[selectedIndexRef.current];
      if (e.key === "Enter" && item) {
        e.preventDefault();
        setSelectedRef.current(item);
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, []);

  // 同步筛选 → URL(可分享、可深链)
  //
  // resetScroll: false 是必须的：开了 scrollRestoration 之后，router 的 onRendered
  // 钩子默认 scrollTo({top:0})。同页 search 变化不是用户主动导航 —— 打字时页面
  // 自己滚到顶（实测：scrollY 900 → 0，且没有任何 scrollIntoView 调用，是 router 干的）。
  useEffect(() => {
    navigate({
      search: {
        user_id: applied.user_id ?? "",
        memory_scope_id: applied.memory_scope_id ?? "",
        status: statusInput,
        page: applied.page,
      },
      replace: true,
      resetScroll: false,
    });
  }, [applied.user_id, applied.memory_scope_id, statusInput, applied.page, navigate]);

  const trimmedUserId = userIdInput.trim() || undefined;
  const trimmedScope = scopeInput.trim() || undefined;

  // 文本输入 300ms debounce → 自动应用
  useEffect(() => {
    const timer = setTimeout(() => {
      setApplied((prev) => {
        if (prev.user_id === trimmedUserId && prev.memory_scope_id === trimmedScope) {
          return prev;
        }
        return { user_id: trimmedUserId, memory_scope_id: trimmedScope, page: 1 };
      });
    }, 300);
    return () => clearTimeout(timer);
  }, [trimmedUserId, trimmedScope]);

  // status 切换立即应用 → 但必须重置 page 到 1
  useEffect(() => {
    setApplied((prev) => (prev.page === 1 ? prev : { ...prev, page: 1 }));
  }, [statusInput]);

  const { data, isPending, isError, isFetching } = useMemories({
    ...applied,
    statuses: statusInput === "ALL" ? undefined : statusInput,
  });

  // 选择集存的是稳定 memory_id（不是行下标）。旧实现用 String(i) 当 key：
  // 选中第 1 页 row0/row1 → 翻页 → 「对比」实际比对第 2 页的 row0/row1，无任何警告。
  // 这里在数据变更后剔除已不存在的 ID，跨页选择不可能残留。
  const itemIds = useMemo(() => (data?.items ?? []).map((m) => m.memory_id), [data]);

  // 键盘导航只在「焦点确实位于列表项上」时接管（opt-in）。
  // 旧实现无条件监听 window keydown：焦点在「下一页」按钮上按 Space 不激活，
  // 按 ArrowUp/ArrowDown 页面不滚动（WCAG 2.1.1）。
  const {
    selectedIndex,
    selectedIds,
    setSelectedIds,
    clearSelection,
  } = useListKeyboardNavigation(itemIds.length, { enabled: true });

  // Enter handler 与 hook 读的是最新值（见上方 itemsRef / selectedIndexRef 声明）
  itemsRef.current = data?.items ?? [];
  selectedIndexRef.current = selectedIndex;

  useEffect(() => {
    setSelectedIds((prev) => {
      const next = pruneSelection(prev, itemIds);
      return next.size === prev.size ? prev : next;
    });
  }, [itemIds, setSelectedIds]);

  const selectableCount = selectionCount(itemIds.length);
  const selectAll = () => setSelectedIds(new Set(itemIds));

  // 筛选 / 分页 / 状态变化 → 滚到结果顶部。
  //
  // 三个旧缺陷（判定逻辑抽到 lib/scroll-anchor.ts 便于单测）：
  //   1. 落点贴着视口最上沿，筛选区被推出视口 → 容器加 scroll-mt-6
  //   2. behavior:"smooth" 不受 CSS 的 prefers-reduced-motion 约束 → 按 matchMedia 决定
  //   3. 筛选框打字也触发滚动（打字时页面自己跑掉）→ 只在分页/状态变化时滚
  useEffect(() => {
    if (!data) return;
    const next: ListState = {
      userId: applied.user_id ?? "",
      scope: applied.memory_scope_id ?? "",
      status: statusInput,
      page: applied.page,
    };
    const trigger = scrollTriggerFor(lastListStateRef.current, next);
    lastListStateRef.current = next;
    if (trigger === null) return;
    resultsRef.current?.scrollIntoView({
      behavior: scrollBehaviorFor(prefersReducedMotion()),
      block: "start",
    });
  }, [data, applied.user_id, applied.memory_scope_id, applied.page, statusInput]);

  const applyFilters = () => {
    setApplied({
      user_id: trimmedUserId,
      memory_scope_id: trimmedScope,
      page: 1,
    });
  };

  const clearFilters = () => {
    setUserIdInput("");
    setScopeInput("");
    setStatusInput("ALL");
  };

  const hasActiveFilter =
    userIdInput.trim() !== "" || scopeInput.trim() !== "" || statusInput !== "ALL";

  const totalPages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;

  const openDetail = (item: AdminMemoryItem) => setSelected(item);
  const onRowKeyDown = (event: React.KeyboardEvent, item: AdminMemoryItem) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      openDetail(item);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="MEMORY BROWSER · 记忆浏览器"
        description={
          data
            ? `${data.total.toLocaleString()} memories · indexed for retrieval`
            : "本地索引多用户视图 · 点击行查看详情与来源反链"
        }
      />

      {/* HERO: 总数大字 + 搜索 + 状态 chip */}
      <section className="animate-editorial-fade-up">
        <p className="section-label mb-3">INDEXED MEMORIES · 索引记忆总数</p>
        <p className="text-display-md text-foreground-intense tabular-nums">
          {(data?.total ?? 0).toLocaleString()}
        </p>
      </section>

      <div className="editorial-rule" />

      {/* 搜索 + 状态 chip 区 */}
      <section className="space-y-4 animate-editorial-fade-up" style={{ animationDelay: "80ms" }}>
        <form
          className="flex flex-col gap-3 sm:flex-row sm:items-center"
          onSubmit={(event) => {
            event.preventDefault();
            applyFilters();
          }}
        >
          <label className="sr-only" htmlFor="filter-user">
            用户 ID
          </label>
          <div className="relative flex-1">
            <Search
              aria-hidden="true"
              className="pointer-events-none absolute left-4 top-1/2 size-4 -translate-y-1/2 text-foreground-muted"
            />
            <Input
              id="filter-user"
              className="pl-11 h-11 rounded-xl"
              placeholder="用户 ID / 记忆 ID / scope..."
              value={userIdInput}
              onChange={(event) => setUserIdInput(event.target.value)}
            />
          </div>
          <label className="sr-only" htmlFor="filter-scope">
            范围
          </label>
          <div className="relative flex-1">
            <Search
              aria-hidden="true"
              className="pointer-events-none absolute left-4 top-1/2 size-4 -translate-y-1/2 text-foreground-muted"
            />
            <Input
              id="filter-scope"
              className="pl-11 h-11 rounded-xl"
              placeholder="范围(默认全部)"
              value={scopeInput}
              onChange={(event) => setScopeInput(event.target.value)}
            />
          </div>
          <Button type="submit" className="sm:w-28">
            <Search aria-hidden="true" /> 检索
          </Button>
          <button
            type="button"
            onClick={() => window.dispatchEvent(new CustomEvent("open-command-palette"))}
            className="hidden md:flex items-center gap-1.5 rounded-xl border border-border bg-background px-3 h-11 text-xs text-foreground-muted hover:bg-background-muted transition-colors"
          >
            <span>Quick switch</span>
            <kbd className="rounded-md bg-background-muted px-1.5 py-0.5 font-mono text-[0.625rem]">⌘K</kbd>
          </button>
        </form>

        <div
          className="flex flex-wrap items-center gap-2"
          role="tablist"
          aria-label="记忆状态筛选"
        >
          <p className="section-label mr-2" aria-hidden="true">
            STATUS
          </p>
          {STATUS_CHIPS.map((chip) => {
            const active = statusInput === chip.value;
            return (
              <button
                key={chip.value}
                role="tab"
                aria-selected={active}
                onClick={() => setStatusInput(chip.value)}
                className={cn(
                  "relative flex items-center gap-1.5 rounded-xl border px-4 py-1.5 text-sm font-medium transition-colors",
                  active
                    ? "border-foreground-intense text-foreground-intense bg-background"
                    : "border-border text-foreground-muted hover:text-foreground-emphasis hover:bg-background-muted",
                  active && "shadow-[inset_0_-1px_0_0_var(--foreground-intense)]",
                )}
              >
                <span className={cn("size-1.5 rounded-full", chip.dot)} aria-hidden="true" />
                {chip.label}
              </button>
            );
          })}
          {hasActiveFilter ? (
            <button
              type="button"
              onClick={clearFilters}
              className="text-xs text-foreground-muted underline-offset-2 hover:underline"
            >
              清空
            </button>
          ) : null}
        </div>
      </section>

      <div className="editorial-rule" />

      {isError ? (
        <EmptyState
          variant="error"
          icon={AlertTriangle}
          title="无法加载记忆列表"
          description="请确认后端服务可达、且在内网可访问。"
          action={{ label: "重试", onClick: () => window.location.reload() }}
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
        {data ? `已加载 ${data.items.length} 条记忆，共 ${data.total} 条` : ""}
      </p>

      <div ref={resultsRef} aria-busy={isFetching} className="scroll-mt-6">
        {data ? (
          <>
            {/* 桌面:editorial card 列表 */}
            <ul className="hidden md:block divide-y divide-border-muted border-t border-b border-border-muted">
              {data.items.map((memory, i) => {
                const isSelected = selectedIds.has(memory.memory_id);
                const isFocused = selectedIndex === i;
                return (
                  <li
                    key={memory.memory_id}
                    {...{ [LIST_ITEM_ATTR]: "true" }}
                    className={cn(
                      "group cursor-pointer row-hover-warm border-l-2 pl-4 -ml-4 pr-2 py-5 animate-editorial-fade-up transition-colors",
                      isSelected
                        ? "border-info bg-info-soft/20"
                        : isFocused
                          ? "border-foreground-intense"
                          : "border-transparent",
                    )}
                    style={{ animationDelay: `${Math.min(i * 40, 400)}ms` }}
                    onClick={() => openDetail(memory)}
                    onKeyDown={(e) => onRowKeyDown(e, memory)}
                    tabIndex={0}
                    aria-label={`打开记忆 ${memory.memory_id}`}
                  >
                    <div className="flex items-baseline gap-3 mb-2">
                      <button
                        type="button"
                        role="checkbox"
                        aria-checked={isSelected}
                        aria-label={`选择记忆 ${memory.memory_id} 以便对比`}
                        className="cursor-pointer select-none text-xs text-foreground-soft hover:text-info focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
                        onClick={(e) => {
                          e.stopPropagation();
                          setSelectedIds((prev) => {
                            const next = new Set(prev);
                            if (next.has(memory.memory_id)) next.delete(memory.memory_id);
                            else next.add(memory.memory_id);
                            return next;
                          });
                        }}
                        title="选中后可对比"
                      >
                        {isSelected ? "☑" : "☐"}
                      </button>
                      <span className="section-label text-[0.625rem]">
                        MEMORY · {memory.memory_id.slice(-3)}
                      </span>
                      <span className="font-mono text-xs text-foreground-soft">
                        {memory.last_recalled_at ? formatTime(memory.last_recalled_at) : "never"}
                      </span>
                      <span className="ml-auto text-sm text-foreground-muted tabular-nums">
                        recalled <strong className="font-semibold text-foreground-intense">{memory.recall_count}×</strong>
                      </span>
                    </div>
                    <p className="text-lg leading-snug text-foreground-intense mb-2 line-clamp-2">
                      {memory.memory_text}
                    </p>
                    <div className="flex flex-wrap items-center gap-3 text-xs text-foreground-muted">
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
                    </div>
                  </li>
                );
              })}
            </ul>

            {/* 移动卡片(触达 ≥44px) */}
            <div className="space-y-2 md:hidden">
              {data.items.map((item) => (
                <Card key={item.memory_id} className="border-border-muted">
                  <CardContent className="p-4">
                    <button
                      type="button"
                      className="flex min-h-11 w-full flex-col gap-1 text-left"
                      onClick={() => openDetail(item)}
                    >
                      <span className="flex items-center justify-between gap-2">
                        <span className="text-sm text-foreground-emphasis line-clamp-2">{item.memory_text}</span>
                        <StatusBadge status={item.memory_status} />
                      </span>
                      <span className="flex gap-2 text-xs text-foreground-muted">
                        <span>{item.conflict_slot ?? "无槽位"}</span>
                        <span>·</span>
                        <span>{formatTime(item.valid_at)}</span>
                        <span>·</span>
                        <span className="font-mono tabular-nums">{item.recall_count}×</span>
                      </span>
                    </button>
                  </CardContent>
                </Card>
              ))}
            </div>

            {/* 分页器 */}
            <nav className="flex items-center justify-between pt-4" aria-label="分页">
              <p className="flex items-center gap-2 text-sm tabular-nums text-foreground-muted">
                {isFetching ? <Loader2 aria-hidden="true" className="size-3.5 animate-spin" /> : null}
                {totalPages > 1
                  ? `第 ${applied.page} / ${totalPages} 页 · 共 ${data.total.toLocaleString()} 条`
                  : `共 ${data.total.toLocaleString()} 条`}
              </p>
              {totalPages > 1 ? (
                <div className="flex gap-2">
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={applied.page <= 1}
                    onClick={() => setApplied({ ...applied, page: applied.page - 1 })}
                  >
                    <ChevronLeft aria-hidden="true" /> 上一页
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={applied.page >= totalPages}
                    onClick={() => setApplied({ ...applied, page: applied.page + 1 })}
                  >
                    下一页 <ChevronRight aria-hidden="true" />
                  </Button>
                </div>
              ) : null}
            </nav>
          </>
        ) : null}
      </div>

      <Sheet open={selected !== null} onOpenChange={(open) => (open ? null : setSelected(null))}>
        <SheetContent className="p-0">
          {selected ? <MemoryDetail memory={selected} /> : null}
        </SheetContent>
      </Sheet>

      {/* 底部操作条:多选时显示 */}
      {selectedIds.size > 0 ? (
        <div className="fixed bottom-0 left-0 right-0 z-40 border-t border-border bg-background/95 backdrop-blur-sm px-6 py-3 flex items-center justify-between animate-editorial-fade-up">
          <div className="flex items-center gap-3 text-sm text-foreground-muted">
            <span className="font-mono tabular-nums text-foreground-emphasis">
              {selectedIds.size}
            </span>
            条已选
            <button
              type="button"
              onClick={clearSelection}
              className="text-xs text-foreground-soft hover:text-foreground-emphasis underline-offset-2 hover:underline"
            >
              清除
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
                <Columns2 aria-hidden="true" className="size-3.5" /> 对比
              </Button>
            ) : null}
            {selectedIds.size > 2 ? (
              <span className="text-xs text-foreground-muted">请选择恰好 2 条以对比</span>
            ) : null}
            <Button
              variant="outline"
              size="sm"
              onClick={selectAll}
              disabled={selectableCount === 0 || selectedIds.size === selectableCount}
            >
              全选
            </Button>
          </div>
        </div>
      ) : null}

      {/* 对比 Sheet */}
      <Sheet open={compareItems !== null} onOpenChange={(open) => (open ? null : setCompareItems(null))}>
        <SheetContent className="w-[720px] sm:max-w-[720px] overflow-y-auto">
          {compareItems ? (
            <div className="space-y-6">
              <div>
                <p className="section-label mb-1">COMPARISON · 记忆对比</p>
                <h2 className="text-2xl font-semibold tracking-tight">并排比较</h2>
              </div>
              <div className="grid grid-cols-2 gap-4">
                {[compareItems[0], compareItems[1]].map((item, idx) => {
                  const other = idx === 0 ? compareItems[1] : compareItems[0];
                  return (
                    <div key={idx} className="rounded-2xl border border-border p-4 space-y-3">
                      <p className="section-label text-[0.625rem]">
                        {idx === 0 ? "LEFT" : "RIGHT"} · {item.memory_id.slice(-6)}
                      </p>
                      <p className="text-sm leading-relaxed text-foreground-intense">
                        {item.memory_text}
                      </p>
                      <dl className="space-y-1.5 text-xs">
                        {[
                          ["用户", item.user_id, other.user_id],
                          ["范围", item.memory_scope_id, other.memory_scope_id],
                          ["状态", item.memory_status, other.memory_status],
                          ["分类", item.data_classification, other.data_classification],
                          ["召回", `${item.recall_count}×`, `${other.recall_count}×`],
                          ["生效", formatTime(item.valid_at), formatTime(other.valid_at)],
                          ["冲突槽", item.conflict_slot ?? "—", other.conflict_slot ?? "—"],
                        ].map(([k, v, otherV]) => {
                          const isDiff = v !== otherV;
                          return (
                            <div key={String(k)} className="flex justify-between gap-2 overflow-hidden">
                              <dt className="shrink-0 text-foreground-muted">{k}</dt>
                              <dd
                                className={cn(
                                  "min-w-0 truncate text-right font-mono",
                                  isDiff ? "text-error" : "text-foreground-emphasis",
                                )}
                              >
                                {v}
                              </dd>
                            </div>
                          );
                        })}
                      </dl>
                    </div>
                  );
                })}
              </div>
              {/* 差异高亮 */}
              <div className="rounded-xl bg-background-muted p-4 text-xs">
                <p className="font-medium text-foreground-emphasis mb-2">差异摘要</p>
                <div className="space-y-1">
                  <p className={cn(compareItems[0].memory_text !== compareItems[1].memory_text ? "text-error" : "text-success")}>
                    {compareItems[0].memory_text !== compareItems[1].memory_text ? "✗ 文本内容不同" : "✓ 文本内容一致"}
                  </p>
                  {compareItems[0].memory_status !== compareItems[1].memory_status ? (
                    <p className="text-error">✗ 状态不同:{compareItems[0].memory_status} vs {compareItems[1].memory_status}</p>
                  ) : (
                    <p className="text-success">✓ 状态一致</p>
                  )}
                  {compareItems[0].data_classification !== compareItems[1].data_classification ? (
                    <p className="text-error">✗ 分类不同:{compareItems[0].data_classification} vs {compareItems[1].data_classification}</p>
                  ) : (
                    <p className="text-success">✓ 分类一致</p>
                  )}
                  {compareItems[0].user_id !== compareItems[1].user_id ? (
                    <p className="text-error">✗ 用户不同:{compareItems[0].user_id} vs {compareItems[1].user_id}</p>
                  ) : (
                    <p className="text-success">✓ 用户一致</p>
                  )}
                </div>
              </div>
            </div>
          ) : null}
        </SheetContent>
      </Sheet>
    </div>
  );
}
