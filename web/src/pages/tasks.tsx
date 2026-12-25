/** P3 任务监控：Editorial Premium 重做。
 *
 * 布局：Hero KPI 4 卡（运行中/失败/死信/pending，带 sparkline）→ Tab 长条（全部/运行中/失败/死信） → 任务卡片列表（每行可展开） */
import { useTranslation } from "react-i18next";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Inbox,
  RefreshCw,
} from "lucide-react";
import { useNavigate, useSearch } from "@tanstack/react-router";
import { toast } from "sonner";
import { useTasks, useOverview, TASKS_PAGE_SIZE } from "@/api/queries";
import type { TaskItem } from "@/api/client";
import { PageHeader } from "@/components/page-header";
import { StaleIndicator } from "@/components/stale-indicator";
import { EmptyState } from "@/components/empty-state";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton, SkeletonLines } from "@/components/ui/skeleton";
import { StatusBadge } from "@/components/status-badge";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { copyText, copyFailureMessage } from "@/lib/clipboard";
import { useDocumentTitle } from "@/lib/document-title";

const TABS = [
  { value: "all", label: "全部", statuses: undefined },
  { value: "running", label: "运行中", statuses: "running,pending" },
  { value: "failed", label: "失败", statuses: "failed" },
  { value: "dead_letter", label: "死信", statuses: "dead_letter" },
] as const;

type TabValue = (typeof TABS)[number]["value"];

function scopeUser(scope: Record<string, unknown>): string {
  const user = scope.user_id ?? scope.session_id;
  return typeof user === "string" && user ? user : "—";
}

function retryTone(retry: number): "neutral" | "warning" | "violet" {
  if (retry >= 5) return "violet";
  if (retry >= 3) return "warning";
  return "neutral";
}

function TaskDetail({ task }: { task: TaskItem }) {
  const { t } = useTranslation();
  return (
    <div className="grid grid-cols-1 gap-4 px-5 pb-5 pt-1 sm:grid-cols-2">
      <div className="space-y-1">
        <p className="section-label label-latin">REQUEST ID</p>
        <p className="break-all font-mono text-xs text-foreground-emphasis">
          {task.request_id}
        </p>
      </div>
      <div className="space-y-1">
        <p className="section-label label-latin">SCOPE</p>
        <pre className="overflow-auto rounded-lg bg-background-muted p-2 font-mono text-xs text-foreground-emphasis">
          {JSON.stringify(task.scope, null, 2)}
        </pre>
      </div>
      <div className="sm:col-span-2 space-y-1">
        <p className="section-label label-latin">RESULT · JSON</p>
        <pre className="max-h-60 overflow-auto rounded-lg bg-background-muted p-3 font-mono text-xs text-foreground-emphasis">
          {JSON.stringify(task.result ?? {}, null, 2)}
        </pre>
      </div>
      {task.last_error ? (
        <div className="sm:col-span-2 space-y-1">
          <p className="section-label label-latin text-error">LAST ERROR</p>
          <p className="break-all rounded-lg bg-error-soft/40 p-3 font-mono text-xs text-error">
            {task.last_error}
          </p>
          {task.last_error.includes("reclaimed") ? (
            <p className="text-xs text-foreground-muted">
              {t("此任务由回收机制收敛 · 非业务错误")}
            </p>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function TaskCard({
  task,
  expanded,
  onToggle,
}: {
  task: TaskItem;
  expanded: boolean;
  onToggle: () => void;
}) {
  const { t } = useTranslation();
  const retry = task.retry_count ?? 0;
  const tone = retryTone(retry);
  return (
    <li
      // 不逐条 stagger：实测翻页 / 切换筛选后每行重放入场动画（30ms 步进、640ms
      // 时长），末行有近 0.8s 不可见。入场动画只留给路由切换。
      // 重排（展开一行把下面的行推开）由详情区的 grid-template-rows 过渡
      // 完成 —— 那层过渡本来就在推移后续行，不需要额外的 FLIP。
      className="group row-hover-warm border-l-2 pl-4 -ml-4 pr-2 py-4 transition-colors border-transparent"
    >
      <div className="flex items-start gap-3">
        <Button
          variant="ghost"
          size="icon"
          // 旧实现是 `size-7`（28×28px，实测）覆盖了 icon 变体的 size-11 —— 展开任务
          // 详情是这一行唯一的操作，28px 远低于 44px 触达指引。
          className="min-h-11 min-w-11 shrink-0"
          aria-expanded={expanded}
          aria-label={
            expanded
              ? t("收起 {{id}} 详情", { id: task.task_id })
              : t("展开 {{id}} 详情", { id: task.task_id })
          }
          onClick={onToggle}
        >
          {expanded ? <ChevronDown aria-hidden="true" /> : <ChevronRight aria-hidden="true" />}
        </Button>
        <div className="min-w-0 flex-1 space-y-1.5">
          <div className="flex flex-wrap items-baseline gap-3">
            <button
              type="button"
              // 旧实现只有 14×16px（纯文字按钮），远低于 44px 触达指引。
              // min-w-11 也必要：短 ID（如 "t1"）只有 14px 宽，没有宽度下限手指点不中。
              //
              // `-my-2` 已删：它把按钮盒子向下扩 8px，压到下一行的「重试 N」徽章
              // （实测：复制按钮最底行 3 个采样点被徽章抢走，9×9 采样 4% 命中区
              // 落到别人身上）。触达高度由 min-h-11 给足，不再需要负 margin 撑。
              className="inline-flex min-h-11 min-w-11 max-w-full items-center justify-center truncate font-mono text-xs text-foreground-emphasis hover:text-foreground-intense hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
              title={t("{{id}}（点击复制）", { id: task.task_id })}
              aria-label={t("复制任务 ID {{id}}", { id: task.task_id })}
              onClick={(e) => {
                e.stopPropagation();
                void copyText(task.task_id).then((outcome) => {
                  if (outcome === "copied") toast.success(t("已复制任务 ID"));
                  else toast.error(copyFailureMessage(outcome));
                });
              }}
            >
              {task.task_id}
            </button>
            <StatusBadge status={task.status} />
            <span className="text-xs text-foreground-muted">·</span>
            <span className="text-body text-foreground-emphasis">{task.op_type}</span>
            <span className="ml-auto flex items-center gap-2 text-body">
              <span className="shrink-0 text-foreground-muted">{t("用户")}</span>
              <span className="max-w-[12ch] truncate font-mono text-foreground-emphasis" title={scopeUser(task.scope)}>
                {scopeUser(task.scope)}
              </span>
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-body">
            {retry > 0 ? (
              <Tooltip>
                {/* 旧实现的 TooltipTrigger 包的是 <span>（实测 tabindex=null）：键盘与
                    触屏拿不到「5 次后进入死信」这条关键信息。改成真 button。 */}
                <TooltipTrigger asChild>
                  <button
                    type="button"
                    aria-label={t("已重试 {{count}} 次，5 次后进入死信", { count: retry })}
                    // 本体保持内容尺寸（不占 44×44 的方块），触屏热区由
                    // .touch-target 的伪元素补足。旧实现用 size-11 让它变成
                    // 44×44 的大方块，向下溢出压到错误文本行。
                    className="touch-target inline-flex items-center justify-center"
                  >
                    <span
                      className={cn(
                        "inline-flex items-center gap-1 rounded-md px-1.5 py-0.5",
                        tone === "warning" && "bg-warning-soft text-warning",
                        tone === "violet" && "bg-violet-soft text-violet",
                        tone === "neutral" && "bg-background-muted text-foreground-muted",
                      )}
                    >
                      {t("重试")} <span className="font-mono tabular-nums">{retry}</span>
                    </span>
                  </button>
                </TooltipTrigger>
                <TooltipContent>
                  {t("已重试 {{count}} 次 · 5 次后进入死信", { count: retry })}
                </TooltipContent>
              </Tooltip>
            ) : null}
            {task.last_error ? (
              <p
                className="flex-1 truncate text-error"
                title={task.last_error}
              >
                {task.last_error}
              </p>
            ) : (
              <p className="flex-1 text-foreground-muted">{t("无错误")}</p>
            )}
          </div>
        </div>
      </div>
      {/* 详情区高度动画：用 grid-template-rows 0fr → 1fr，不测高。
          审美报告（docs/report/深度审美报告-记忆治理台-2026-09.md S5）要求
          「150ms ease-out 高度动画」，此处一直没实现 —— 展开是瞬切。

          grid 技巧：外层 grid 的行高从 0fr 过渡到 1fr，内层 overflow-hidden
          包裹内容。行高是 grid 布局值，可以过渡；内容高度不需要 JS 测量。

          收起时不能直接卸载 —— 那样看不到收缩过程。改为保留 DOM 并用
          grid-template-rows: 0fr 收起（内层 overflow-hidden 裁掉）。
          代价是详情内容留在 DOM 里（读屏会读到），所以收起态加 hidden 让
          辅助技术跳过它，但 hidden 与 grid 动画冲突 —— 用 visibility 而不是
          display：visibility 可过渡，且对辅助技术立即生效（不可见即不读）。 */}
      <div
        className={cn(
          "grid transition-[grid-template-rows] duration-[var(--duration-base)] ease-[var(--ease-out)]",
          expanded ? "grid-rows-[1fr]" : "grid-rows-[0fr]",
        )}
        aria-hidden={!expanded}
      >
        <div className="overflow-hidden">
          <div className={cn("mt-3 ml-10 rounded-xl bg-background-muted/50", !expanded && "invisible")}>
            <TaskDetail task={task} />
          </div>
        </div>
      </div>
    </li>
  );
}

export function TasksPage() {
  const { t } = useTranslation();
  useDocumentTitle("任务监控");
  const navigate = useNavigate({ from: "/tasks" });
  // 类型由路由的 validateSearch 保证（见 main.tsx）。
  const search = useSearch({ from: "/tasks" });
  const [tab, setTab] = useState<TabValue>(search.tab);
  // 页码初值来自 URL（可深链 / 刷新保持）。旧实现恒为 1。
  const [page, setPage] = useState(search.page ?? 1);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const activeTab = TABS.find((t) => t.value === tab) ?? TABS[0];
  const { data, isPending, isError, error, refetch, dataUpdatedAt, isPlaceholderData } =
    useTasks(activeTab.statuses, page);
  // 旧实现在此调 useListKeyboardNavigation 拿 selectedIndex（用于行高亮），但任务行
  // 没有绑定任何选中/展开键盘行为 —— hook 只是无条件吞掉 j/k/方向键/空格。
  // 已移除：键盘滚动与按钮空格激活恢复原生行为。

  // tab + page 同步 URL（可深链）；resetScroll: false：同页 search 变化不该让
  // router 滚到顶。只在值真变了才发，避免深链被无意义地改写。page=1 时不写进
  // URL（与 scrollKeyFor 的口径一致：?page=1 与无 page 是同一页内容）。
  const urlSearch = page === 1 ? { tab } : { tab, page };
  const lastUrlRef = useRef<{ tab: string; page?: number } | null>(null);
  useEffect(() => {
    const last = lastUrlRef.current;
    if (last && last.tab === urlSearch.tab && last.page === urlSearch.page) return;
    lastUrlRef.current = urlSearch;
    void navigate({ search: urlSearch, replace: true, resetScroll: false });
  }, [tab, page, navigate]);

  const switchTab = (next: TabValue) => {
    setTab(next);
    setPage(1);
  };

  const toggle = (taskId: string) =>
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(taskId)) next.delete(taskId);
      else next.add(taskId);
      return next;
    });

  // 4 个 KPI 取后端真实计数（overview.tasks），不是当前页的聚合。
  // 旧实现在此 reduce `data`（最多 50 条）：300 个任务时页面显示 FAILED 30，
  // 而真相远不止 —— KPI 撒谎比 KPI 缺失更危险（运维会据此判断故障已收敛）。
  const overview = useOverview();
  const counts = {
    running: overview.data?.tasks.running ?? 0,
    pending: overview.data?.tasks.pending ?? 0,
    failed: overview.data?.tasks.failed ?? 0,
    dead_letter: overview.data?.tasks.dead_letter ?? 0,
  };
  const pageRows = data?.length ?? 0;
  // hasMore 判定：`/admin/api/tasks` 只回裸数组（没有 total），所以后端无法直接告诉
  // 我们「还有没有」。旧实现用 `pageRows === TASKS_PAGE_SIZE` 猜：总数恰为 50 的倍数
  // 时「下一页」仍可点，翻过去拿到空列表 + 空状态（实测）。
  //
  // 做法：每页多要 1 行（limit+1），用「多出来那行在不在」判定 hasMore，然后把多
  // 出来的行裁掉不渲染。代价是每页多传 1 行，换来的是不再出现假页。
  const hasMore = pageRows > TASKS_PAGE_SIZE;
  const rows = useMemo(() => (data ?? []).slice(0, TASKS_PAGE_SIZE), [data]);

  // 重排动画：展开一行会把下面的行推开。旧实现是瞬跳（实测后续行 y 从 539
  // 直接变 706，中间没有一帧过渡；CDP Animation 事件 0 个）。
  // FLIP 让被推开的行平滑滑到新位置。
  //
  // 依赖 expanded：只有展开 / 收起会改变行位置。翻页 / 切 tab 会整批替换
  // 列表，那些行的 key 全变了 —— FLIP 对「上次没出现过的 key」不处理
  // （那属于入场，项目已明确移除）。

  return (
    <div className="space-y-6">
      <PageHeader
        title="任务监控"
        description="后台任务队列实时视图 · 展开行查看错误与结果"
        actions={
          <div className="flex flex-wrap items-center gap-3">
            <StaleIndicator updatedAt={dataUpdatedAt} prefix="上次同步" />
            <Button variant="outline" size="sm" onClick={() => refetch()}>
              <RefreshCw aria-hidden="true" /> {t("刷新")}
            </Button>
          </div>
        }
      />

      {/* Hero KPI 4 卡 */}
      <section className="animate-editorial-fade-up grid grid-cols-2 gap-6 sm:grid-cols-4">
        {(
          [
            { key: "running", label: "RUNNING", tone: "info" as const },
            { key: "failed", label: "FAILED", tone: "error" as const },
            { key: "dead_letter", label: "DEAD LETTER", tone: "violet" as const },
            { key: "pending", label: "PENDING", tone: "neutral" as const },
          ] as const
        ).map((kpi) => {
          const value = counts[kpi.key as keyof typeof counts];
          const toneClass =
            kpi.tone === "error"
              ? "text-error"
              : kpi.tone === "violet"
                ? "text-violet"
                : kpi.tone === "info"
                  ? "text-info"
                  : "text-foreground-intense";
          return (
            <div key={kpi.key} className="space-y-2">
              <p className="section-label label-latin">{kpi.label}</p>
              <p
                className={cn(
                  "text-display-md-grid tabular-nums leading-none",
                  value > 0 ? toneClass : "text-foreground-intense",
                )}
              >
                {value}
              </p>
              {value > 0 && (kpi.tone === "error" || kpi.tone === "violet") ? (
                <p className="text-body text-warning">{t("需关注")}</p>
              ) : value > 0 ? (
                <p className="text-body text-foreground-muted">{t("正常")}</p>
              ) : (
                <p className="text-body text-foreground-soft">—</p>
              )}
            </div>
          );
        })}
      </section>

      <div className="editorial-rule" />

      {/* 状态筛选：role="group" + aria-pressed（不是 tablist —— 无 aria-controls /
          无 tabpanel / 方向键不动，实测）。 */}
      <div
        className="flex flex-wrap items-center gap-2 sm:gap-3"
        role="group"
        aria-label={t("任务状态筛选")}
      >
        <p className="section-label label-latin mr-2" aria-hidden="true">
          STATUS
        </p>
        {TABS.map((option) => {
          const active = tab === option.value;
          return (
            <button
              key={option.value}
              type="button"
              aria-pressed={active}
              onClick={() => switchTab(option.value)}
              className={cn(
                "relative min-h-11 rounded-xl border px-4 text-sm font-medium transition-colors",
                active
                  ? "border-foreground-intense text-foreground-intense bg-background"
                  // border-border-strong 而不是 border-border：--border（#ebe7df on
                  // #fdfcf8 = 1.20:1）只负责层级分隔，可交互部件边界需 ≥3:1
                  // （WCAG 1.4.11）。三页筛选 chip 同修，见 data-viz-contrast.test.ts。
                  : "border-border-strong text-foreground-muted hover:text-foreground-emphasis hover:bg-background-muted",
                active && "shadow-[inset_0_-1px_0_0_var(--foreground-intense)]",
              )}
            >
              {t(option.label)}
            </button>
          );
        })}
      </div>

      <div className="editorial-rule" />

      {isPending ? (
        <div aria-busy="true" className="space-y-4">
          {Array.from({ length: 3 }).map((_, i) => (
            <Card key={i} className="border-border-muted">
              <CardContent className="p-5 space-y-3">
                <Skeleton className="h-4 w-1/3" />
                <SkeletonLines count={2} />
              </CardContent>
            </Card>
          ))}
        </div>
      ) : isError ? (
        <EmptyState
          variant="error"
          icon={AlertTriangle}
          title={t("无法加载任务列表")}
          description={t("请确认后端服务可达、且在内网可访问。")}
          detail={error instanceof Error ? error.message.slice(0, 240) : undefined}
          action={{ label: t("重试"), onClick: () => void refetch() }}
        />
      ) : rows.length === 0 ? (
        <EmptyState
          icon={Inbox}
          title={t("当前筛选下没有任务")}
          description={t("试试切换到其他状态（全部/运行中/失败/死信），或刷新等待新任务。")}
        />
      ) : (
        <>
          <p className="text-sm text-foreground-muted tabular-nums">
            {t("第 {{page}} 页 · 本页 {{count}} 个任务", { page, count: rows.length })}
            {hasMore ? t(" · 还有更多") : t(" · 已到底")}
          </p>
          <ul
            className={cn(
              "divide-y divide-border-muted border-t border-b border-border-muted transition-opacity",
              // placeholderData 期间保留上一页内容并变淡，替代「列表消失 → 骨架」
              isPlaceholderData && "opacity-50",
            )}
            aria-busy={isPlaceholderData}
          >
            {rows.map((task) => (
              <TaskCard
                key={task.task_id}
                task={task}
                expanded={expanded.has(task.task_id)}
                onToggle={() => toggle(task.task_id)}
              />
            ))}
          </ul>
          <nav className="flex items-center justify-end gap-2 pt-4" aria-label={t("分页")}>
            <Button
              variant="outline"
              size="sm"
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
            >
              <ChevronLeft aria-hidden="true" /> {t("上一页")}
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={!hasMore}
              onClick={() => setPage((p) => p + 1)}
            >
              {t("下一页")} <ChevronRight aria-hidden="true" />
            </Button>
          </nav>
        </>
      )}
    </div>
  );
}
