/** 总览页：Hero KPI → System Pulse → Needs Attention → 服务身份 → 4 张分布 → L3 + 5min 吞吐 → 治理快览。
 * 设计原则与历史决策见 docs/admin/overview.md */

import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  Activity,
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Database,
  ListTodo,
  RefreshCw,
  Server,
  ShieldAlert,
} from "lucide-react";
import { toast } from "sonner";
import { useHealthDetail, useOverview, useReclaimOrphanTasks } from "@/api/queries";
import { PageHeader } from "@/components/page-header";
import { StatusBadge } from "@/components/status-badge";
import { Sparkline } from "@/components/sparkline";
import { Heatmap } from "@/components/heatmap";
import { StaleIndicator } from "@/components/stale-indicator";
import { RefreshCountdown } from "@/components/refresh-countdown";
import { EmptyState } from "@/components/empty-state";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import { AppLink } from "@/components/app-link";
import {
  CLASSIFICATION_ORDER,
  DistributionBars,
  MEMORY_STATUS_ORDER,
  SOURCE_TYPE_ORDER,
  TASK_STATUS_ORDER,
} from "@/components/distribution-bars";
import { formatUptime, Mini, Row, truncateMiddle } from "@/components/overview-parts";
import { deltaTone, deltaToneClass, type DeltaPolarity } from "@/lib/delta-tone";
import { OverviewHero } from "@/components/overview-hero";
import { QueueMeter } from "@/components/queue-meter";
import { BorderBeam } from "@appica/ui-react/border-beam";
import { useDocumentTitle } from "@/lib/document-title";
import { currentLocale } from "@/lib/i18n";

type OverviewSnapshot = { ACTIVE: number; running: number; failed: number };

/** System Pulse 的一格仪表。
 *
 * meter 是可选的量表：只有「水位」类指标（队列占用）才有刻度，
 * 其余指标（任务数、运行时长）加量表只是噪声。
 */
type PulseTile = {
  label: string;
  value: string;
  suffix: string;
  tone: "error" | "neutral";
  delta: number | undefined;
  polarity: DeltaPolarity;
  trend: number[] | undefined;
  meter?: {
    /** 占用百分比（0–100）。 */
    pct: number;
    /** 警戒档：ok 正常 / warning 逼近上限 / error 即将溢出。 */
    level: "ok" | "warning" | "error";
  };
};

const REFETCH_SECONDS = 30;

export function OverviewPage() {
  const { t } = useTranslation();
  useDocumentTitle("总览");
  const { data, isPending, isError, error, refetch, dataUpdatedAt } = useOverview();
  const health = useHealthDetail();
  const reclaim = useReclaimOrphanTasks();
  // delta 计算：每次 fetch 把"上次成功的 snapshot"作为 prev，下一次 fetch 时再换。
  // 用 ref 保存"上次成功值"，state 保存"当前 prev（供渲染读取）"，避免 prev 永远是当前值的 bug。
  const lastSnapshotRef = useRef<OverviewSnapshot | null>(null);
  const [prevValues, setPrevValues] = useState<OverviewSnapshot | null>(null);

  useEffect(() => {
    if (!data) return;
    const snapshot: OverviewSnapshot = {
      ACTIVE: data.memories.ACTIVE ?? 0,
      running: data.tasks.running ?? 0,
      failed: (data.tasks.failed ?? 0) + (data.tasks.dead_letter ?? 0),
    };
    setPrevValues(lastSnapshotRef.current);
    lastSnapshotRef.current = snapshot;
  }, [dataUpdatedAt, data]);

  useEffect(() => {
    // 倒计时已抽到 <RefreshCountdown />：旧实现把它放在本页 state 里，
    // 于是整个 overview 树每秒重渲染一次（实测空闲 5s 内 18 次
    // characterData 变更）。独立组件把重渲染范围限制在那个数字上。
  }, [dataUpdatedAt]);

  const activeMemories = data?.memories.ACTIVE ?? 0;

  // 错误分两种：从来没有数据（整页错误态）与「有旧数据但本次刷新失败」。
  // 旧实现只要 isError 就整页换成错误态：实测 30s 轮询里一次失败就把 hero 数字、
  // 4 张 pulse 卡全换成「无法加载总览数据」。现在保留旧值，顶部条幅提示。
  const hasStaleData = isError && data !== undefined;

  if (isPending) {
    return (
      <div aria-busy="true" className="space-y-4">
        <PageHeader title="总览" />
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          {Array.from({ length: 4 }).map((_, index) => (
            <Skeleton key={index} className="h-24 rounded-xl" />
          ))}
        </div>
        <Skeleton className="h-48 rounded-xl" />
      </div>
    );
  }

  if (isError && !hasStaleData) {
    const errMsg = error instanceof Error ? error.message : String(error);
    return (
      <div className="space-y-4">
        <PageHeader title="总览" />
        <EmptyState
          variant="error"
          icon={AlertTriangle}
          title={t("无法加载总览数据")}
          description={t("请确认后端服务可达。")}
          detail={errMsg.slice(0, 240)}
          action={{ label: t("重试"), onClick: () => void refetch() }}
        />
      </div>
    );
  }

  // Hooks 必须在 early return 之前调用（Rules of Hooks)
  // data 不可达时 useCountUp 用 0 占位，数据加载后会从 0 缓动到真实值

  const failed = (data.tasks.failed ?? 0) + (data.tasks.dead_letter ?? 0);
  const failedTasks = data.recent_failed_tasks ?? [];
  const queueUsed = data.l3.max_pending_tasks - data.l3.available_capacity;
  const queuePct = Math.round((queueUsed / Math.max(1, data.l3.max_pending_tasks)) * 100);
  const hasFailedTasks = failedTasks.length > 0;
  const unhealthy = failed > 0 || data.l3.available_capacity === 0 || hasFailedTasks;
  const throughput = data.throughput_5min;
  const totalOps = throughput.append_ok.count + throughput.append_fail.count + throughput.recall_ok.count + throughput.recall_fail.count;

  const activeDelta = prevValues?.ACTIVE !== undefined ? activeMemories - prevValues.ACTIVE : 0;

  // 每个指标的极性显式声明：数值变大是好事还是坏事。
  // 旧实现每处各写一遍 `delta > 0 ? "text-error" : "text-success"`，
  // 把「有效记忆增加」染成红色 —— 语义色与业务含义相反。
  //
  // suffix 是给人读的旁白（F11）：界面 lang="zh-CN"，旧实现却是 tasks /
  // needs attention / all clear / % used / stable —— 实测页面上 30 处纯英文片段。
  // label 仍保留英文（RUNNING / FAILED / UPTIME 走 label-latin，是既定设计）：
  // 标签是字段名，旁白是数据。
  const pulses: PulseTile[] = [
    {
      label: "RUNNING",
      value: String(data.tasks.running ?? 0),
      suffix: t("个任务"),
      tone: "neutral" as const,
      delta: prevValues?.running !== undefined ? (data.tasks.running ?? 0) - prevValues.running : undefined,
      polarity: "lower-better" as DeltaPolarity,
      trend: data.trends?.running_tasks_24h ?? [],
    },
    {
      label: "FAILED",
      value: String(failed),
      // F15：旧实现声明 tone: "warning" 却在渲染时写 `pulse.tone === "warning" ?
      // "text-error"` —— 数字是 error 红（实测 rgb(194,38,27)），紧邻的「需关注」
      // 徽章是 warning 橙，同一状态两种色。统一成 error。
      tone: failed > 0 ? ("error" as const) : ("neutral" as const),
      suffix: failed > 0 ? t("需关注") : t("全部正常"),
      delta: prevValues ? failed - prevValues.failed : undefined,
      polarity: "lower-better" as DeltaPolarity,
      trend: data.trends?.failed_24h ?? [],
    },
    {
      label: "L3 QUEUE",
      value: `${queueUsed}/${data.l3.max_pending_tasks}`,
      suffix: t("已用 {{pct}}%", { pct: queuePct }),
      tone: "neutral" as const,
      delta: undefined,
      polarity: "lower-better" as DeltaPolarity,
      trend: data.trends?.l3_queue_24h ?? [],
      // 队列水位带一根量表：光看「47/1000」这个分数，读者不知道水位线在哪。
      // 80% 以上转 warning 色（逼近上限），95% 以上转 error（要溢出了）。
      meter: {
        pct: queuePct,
        level: queuePct >= 95 ? ("error" as const) : queuePct >= 80 ? ("warning" as const) : ("ok" as const),
      },
    },
    {
      label: "UPTIME",
      value: formatUptime(health.data?.uptime_seconds ?? 0),
      suffix: health.data ? t("稳定运行") : "—",
      tone: "neutral" as const,
      delta: undefined,
      polarity: "higher-better" as DeltaPolarity,
      // 旧实现这里画的是 recall_24h —— 运行时长根本没有「趋势」，用检索量当趋势
      // 是把两个无关指标绑在一起（实测 aria-label 写「UPTIME 过去 24h 趋势」）。
      trend: [],
    },
  ];

  return (
    <div className="space-y-6">
      {/* 刷新失败但仍有旧数据：保留仪表盘，顶部说明「下面的数字是旧的」。 */}
      {hasStaleData ? (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-3 rounded-xl border border-warning-strong/30 bg-warning-soft px-4 py-3"
        >
          <AlertTriangle aria-hidden="true" className="size-4 shrink-0 text-warning" />
          <p className="min-w-0 flex-1 text-sm text-foreground-emphasis">
            {t("刷新失败，下面是上一次成功的数据。")}
            <span className="ml-1 break-words font-mono text-xs text-warning">
              {error instanceof Error ? error.message.slice(0, 160) : ""}
            </span>
          </p>
          <Button variant="outline" size="sm" onClick={() => void refetch()}>
            <RefreshCw aria-hidden="true" /> {t("重试")}
          </Button>
        </div>
      ) : null}
      <PageHeader
        title="总览"
        actions={
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="sr-only" aria-live="polite">
              {unhealthy ? t("存在需关注项") : t("状态正常")}
            </span>
            {unhealthy ? (
              <Badge variant="warning">{t("需关注")}</Badge>
            ) : (
              <Badge variant="secondary">{t("正常")}</Badge>
            )}
            <RefreshCountdown
              startedAt={dataUpdatedAt || Date.now()}
              intervalSeconds={REFETCH_SECONDS}
              showIcon
              warnLastSeconds={3}
              className="text-foreground-muted"
            />
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                refetch();
                void health.refetch();
              }}
              aria-label={t("立即刷新")}
            >
              <RefreshCw aria-hidden="true" /> {t("刷新")}
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() =>
                reclaim.mutate(undefined, {
                  onSuccess: (result) => {
                    toast.success(
                      result.reclaimed_count === 0
                        ? t("没有需要回收的孤儿任务")
                        : t("回收了 {{count}} 个孤儿任务", {
                            count: result.reclaimed_count,
                          }),
                    );
                  },
                  onError: (err) =>
                    toast.error(
                      t("回收失败：{{message}}", {
                        message: err instanceof Error ? err.message : String(err),
                      }),
                    ),
                })
              }
              disabled={reclaim.isPending}
              aria-label={t("回收孤儿 running 任务")}
            >
              <ShieldAlert aria-hidden="true" /> {t("回收孤儿")}
            </Button>
          </div>
        }
      />

      {/* HERO: 单一 96px 数字作为「今天的头条事实」+ 24h sparkline 趋势 */}
      <OverviewHero
        activeMemories={activeMemories}
        trend={data.trends?.active_memories_24h}
        activeDelta={activeDelta}
        dataUpdatedAt={dataUpdatedAt}
        refetchSeconds={REFETCH_SECONDS}
        normalCount={data.by_classification.normal ?? 0}
        personalCount={data.by_classification.personal ?? 0}
      />

      <div className="editorial-rule my-10" />

      {/* SYSTEM PULSE: 4 个 48px 副 KPI，各自一张仪表瓦片（不用卡片阴影，只用细边框
          + 左上角的微渐变，让数字像刻在面板上）。 */}
      <section className="animate-editorial-fade-up" style={{ animationDelay: "60ms" }}>
        <p className="section-label mb-5">{t("SYSTEM PULSE · 系统脉搏")}</p>
        <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
          {pulses.map((pulse, index) => (
            <div
              key={pulse.label}
              className="pulse-tile animate-editorial-fade-up space-y-3"
              style={{ animationDelay: `${120 + index * 60}ms` }}
            >
              <p className="section-label label-latin">{pulse.label}</p>
              <p
                className={cn(
                  "text-display-md-grid tabular-nums leading-none",
                  pulse.tone === "error" ? "text-error" : "text-foreground-intense",
                )}
              >
                {pulse.value}
              </p>
              {pulse.meter ? (
                <QueueMeter pct={pulse.meter.pct} level={pulse.meter.level} />
              ) : null}
              {pulse.trend && pulse.trend.length > 1 ? (
                <Sparkline
                  data={pulse.trend}
                  width={180}
                  height={28}
                  fill
                  smooth
                  strokeClass={pulse.tone === "error" ? "stroke-error" : "stroke-foreground-emphasis"}
                  endClass={pulse.tone === "error" ? "fill-error" : "fill-foreground-intense"}
                  ariaLabel={t("{{label}} 过去 24h 趋势", { label: t(pulse.label) })}
                />
              ) : null}
              <p className="flex items-center gap-2 text-sm text-foreground-muted">
                <span>{pulse.suffix}</span>
                {pulse.delta !== undefined && pulse.delta !== 0 ? (
                  <span
                    className={cn(
                      "flex items-center text-xs tabular-nums",
                      deltaToneClass(deltaTone(pulse.delta, pulse.polarity)),
                    )}
                    aria-label={
                      pulse.delta > 0
                        ? t("增加 {{delta}}", { delta: pulse.delta })
                        : t("减少 {{delta}}", { delta: -pulse.delta })
                    }
                  >
                    {pulse.delta > 0 ? (
                      <ArrowUp aria-hidden="true" className="size-3" />
                    ) : (
                      <ArrowDown aria-hidden="true" className="size-3" />
                    )}
                    {Math.abs(pulse.delta)}
                  </span>
                ) : null}
              </p>
            </div>
          ))}
        </div>
      </section>

      {/* NEEDS ATTENTION: 纵向 editorial 列表。外沿一圈错误色 BorderBeam（9s 一圈，
          1px）—— 只在确实有失败/死信任务时渲染，光带本身就是「有事发生」的信号。

          光带改成**悬停才亮**（revealOn="hover"）：DESIGN.md §1「不做常驻循环动画
          （只有倒计时最后 3s 与 fetch 进度条在动）」—— 一个常驻 9 秒一圈的循环
          动效放在页面正文里，会把「仪器克制」变成「展台霓虹」。
          而这一块本来就是「有问题才出现」的告警区，用户会主动去看；
          悬停才亮既保住了「有事发生」的信号，又不常驻。
          showOnTouch 让触屏设备仍能看到（触屏没有 hover）。 */}
      {hasFailedTasks || failed > 0 ? (
        <BorderBeam
          color="var(--error)"
          length={8}
          thickness={1}
          speed={9}
          revealOn="hover"
          showOnTouch
          className="animate-editorial-fade-up rounded-2xl"
          style={{ animationDelay: "120ms" }}
        >
          <section className="rounded-[inherit] border border-error/30 border-l-[3px] border-l-error bg-error-soft/15 py-4 pl-5 pr-4">
          <div className="mb-4 flex items-baseline justify-between">
            <p className="section-label text-error">{t("NEEDS ATTENTION · 需关注")}</p>
            <AppLink
              to="/tasks"
              search={{
                tab: failedTasks[0]?.status === "dead_letter" ? "dead_letter" : "failed",
              }}
              // inline-flex + min-h-11：旧实现是纯内联链接（实测 47×20），
              // 远低于 44px 触达指引。
              className="inline-flex min-h-11 items-center text-sm text-foreground-emphasis hover:underline"
            >
              {failed} →
            </AppLink>
          </div>
          <ul className="divide-y divide-border-muted border-y border-border-muted">
            {failedTasks.slice(0, 5).map((task) => (
              <li
                key={task.task_id}
                className="flex items-center justify-between gap-4 py-3 group"
              >
                <div className="flex min-w-0 flex-1 items-center gap-4">
                  <span
                    aria-hidden="true"
                    className="block size-1.5 shrink-0 rounded-full bg-error"
                  />
                  <AppLink
                    to="/tasks"
                    search={{
                      tab: task.status === "dead_letter" ? "dead_letter" : "failed",
                    }}
                    // inline-flex + min-h-11：旧实现是纯内联链接（实测 176×20），
                    // 远低于 44px 触达指引。
                    className="inline-flex min-h-11 items-center truncate font-mono text-sm text-foreground-emphasis hover:underline"
                    title={task.task_id}
                  >
                    {truncateMiddle(task.task_id, 16, 8)}
                  </AppLink>
                  <StatusBadge status={task.status} />
                  {/* min-w-0 + truncate：op_type 是不可断的英文标识符
                      （memory.append）。在 flex 容器里它没有宽度约束时
                      会撑开整个行 —— 200% 根字号下实测页面横向溢出 81px。
                      truncate 需要 min-w-0（flex 子项默认 min-width:auto，
                      不肯收缩到内容以下）。 */}
                  <span className="min-w-0 truncate text-sm text-foreground-muted">
                    {task.op_type}
                  </span>
                </div>
                {task.last_error ? (
                  <span
                    className="hidden max-w-[40%] truncate font-mono text-xs text-error md:block"
                    title={task.last_error}
                  >
                    {task.last_error}
                  </span>
                ) : null}
              </li>
            ))}
          </ul>
          </section>
        </BorderBeam>
      ) : null}

      {/* 服务身份 */}
      <Card variant="elevated" className="animate-editorial-fade-up" style={{ animationDelay: "140ms" }}>
        <CardHeader className="border-b border-border-muted pb-3">
          <CardTitle className="flex items-center gap-2 text-base">
            <Server aria-hidden="true" className="size-4" /> {t("服务身份")}
          </CardTitle>
          <CardDescription className="text-body">
            {t("版本 / 环境 / 关键开关（运行时只读视图）")}
          </CardDescription>
        </CardHeader>
        <CardContent>
          {health.isPending ? (
            <div aria-busy="true" className="space-y-2">
              <Skeleton className="h-4 w-1/2" />
              <Skeleton className="h-4 w-1/3" />
            </div>
          ) : health.isError ? (
            <p className="text-body text-foreground-muted">{t("无法加载服务身份")}</p>
          ) : health.data ? (
            <dl className="grid grid-cols-1 gap-x-6 gap-y-3 text-sm sm:grid-cols-2">
              <Row label="应用版本">
                <span className="font-mono">{health.data.app.version}</span>
                <Badge variant="secondary" className="ml-2">{health.data.app.environment}</Badge>
              </Row>
              <Row label="运行时间">{formatUptime(health.data.uptime_seconds)}</Row>
              <Row label="Alembic">
                {health.data.alembic_current ? (
                  <>
                    <span className="font-mono">{health.data.alembic_current}</span>
                    <Badge variant="secondary" className="ml-2">head</Badge>
                  </>
                ) : (
                  <span className="text-foreground-muted">—</span>
                )}
              </Row>
              <Row label="DB 连接池">
                <Database aria-hidden="true" className="mr-1 inline size-3" />
                <span className="font-mono tabular-nums">
                  {health.data.db_pool.checked_out}/{health.data.db_pool.size}
                </span>
                {health.data.db_pool.max_overflow !== null ? (
                  <span className="ml-1 text-foreground-muted">
                    +{health.data.db_pool.max_overflow}
                  </span>
                ) : null}
              </Row>
              <Row label="gRPC">
                <span className="font-mono tabular-nums">
                  {health.data.grpc.enabled
                    ? `${health.data.grpc.host}:${health.data.grpc.port}`
                    : t("未启用")}
                </span>
              </Row>
              <Row label="关键开关">
                <div className="flex flex-wrap gap-1">
                  <Badge variant={health.data.flags.memory_l2_llm_enabled ? "secondary" : "outline"}>
                    L2 LLM {health.data.flags.memory_l2_llm_enabled ? t("开") : t("关")}
                  </Badge>
                  <Badge variant={health.data.flags.memory_decay_enabled ? "secondary" : "outline"}>
                    Decay {health.data.flags.memory_decay_enabled ? t("开") : t("关")}
                  </Badge>
                  <Badge variant="outline">
                    {t("抽取")} {health.data.flags.memory_infer_facts ? t("开") : t("关")}
                  </Badge>
                </div>
              </Row>
              <Row label="P0 白名单">
                {health.data.flags.memory_p0_slots.length > 0 ? (
                  <div className="flex flex-wrap gap-1">
                    {health.data.flags.memory_p0_slots.map((slot) => (
                      <Badge key={slot} variant="warning">
                        {slot}
                      </Badge>
                    ))}
                  </div>
                ) : (
                  <span className="text-foreground-muted">{t("空 · 全部 slot 可见")}</span>
                )}
              </Row>
            </dl>
          ) : null}
        </CardContent>
      </Card>

      <div className="grid grid-cols-1 gap-6 sm:grid-cols-2 xl:grid-cols-3">
        {[
          { title: "任务状态", description: "实时快照", rows: TASK_STATUS_ORDER, counts: data.tasks, className: undefined as string | undefined, variant: "default" as const },
          { title: "数据分类", description: "合规审计", rows: CLASSIFICATION_ORDER, counts: data.by_classification, className: undefined, variant: "default" as const },
          { title: "记忆来源", description: "人工干预量", rows: SOURCE_TYPE_ORDER, counts: data.by_source_type, className: undefined, variant: "default" as const },
          { title: "记忆状态", description: "本地索引 · 长期趋势观察对象", rows: MEMORY_STATUS_ORDER, counts: data.memories, className: "sm:col-span-2 xl:col-span-3", variant: "hero" as const },
        ].map(({ className, ...cfg }) => (
          /* col-span 必须挂在 grid item 上。旧实现把 className 传给 DistributionBars
             → 它落在内层 <Card> 上，而这个 wrapper 才是 grid item（实测
             card.gridColumn="span 3" 但 parentDiv.gridColumn="auto"），span 完全
             不生效：「记忆状态」卡 357px 而非 1120px，右侧空 763px（网格宽 68%）。
             对比 L3 区块的 Card 直接是 grid 子元素，lg:col-span-2 实测 739px 正确。 */
          <div key={cfg.title} className={className}>
            <DistributionBars {...cfg} />
          </div>
        ))}
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <Card variant="elevated" className="animate-editorial-fade-up" style={{ animationDelay: "200ms" }}>
          <CardHeader className="border-b border-border-muted pb-3">
            <CardTitle className="flex items-center gap-2 text-base">
              <ListTodo aria-hidden="true" className="size-4" /> {t("L3 后台写")}
            </CardTitle>
            <CardDescription className="text-body">{t("执行器与队列")}</CardDescription>
          </CardHeader>
          <CardContent>
            <dl className="grid grid-cols-2 gap-3">
              <Mini label="写模式" value={data.l3.write_mode} mono />
              <Mini label="worker" value={String(data.l3.executor_workers)} />
              <Mini label="待写" value={String(data.l3.pending_write_tasks)} warn={data.l3.pending_write_tasks > 0} />
              <Mini label="清理" value={String(data.l3.cleanup_tasks)} warn={data.l3.cleanup_tasks > 0} />
              <Mini label="剩余容量" value={String(data.l3.available_capacity)} />
              <Mini label="队列" value={`${queueUsed}/${data.l3.max_pending_tasks}`} />
            </dl>
          </CardContent>
        </Card>

        <Card variant="elevated" className="animate-editorial-fade-up lg:col-span-2" style={{ animationDelay: "240ms" }}>
          <CardHeader className="border-b border-border-muted pb-3">
            <div className="flex items-start justify-between">
              <div>
                <CardTitle className="flex items-center gap-2 text-base">
                  <Activity aria-hidden="true" className="size-4" /> {t("5min 吞吐")}
                </CardTitle>
                <CardDescription className="text-body">
                  {t("滑动窗口（{{total}} 次操作）· 失败率仅统计 append", {
                    total: totalOps,
                  })}
                </CardDescription>
              </div>
              <dl className="hidden sm:grid grid-cols-4 gap-3 text-right">
                <div>
                  <dt className="text-xs text-foreground-muted">append ok</dt>
                  <dd className="font-mono text-sm tabular-nums text-success">
                    {throughput.append_ok.count}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-foreground-muted">append fail</dt>
                  <dd className={cn("font-mono text-sm tabular-nums", throughput.append_fail.count > 0 ? "text-error" : "text-foreground-emphasis")}>
                    {throughput.append_fail.count}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-foreground-muted">recall ok</dt>
                  <dd className="font-mono text-sm tabular-nums text-foreground-emphasis">
                    {throughput.recall_ok.count}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-foreground-muted">recall fail</dt>
                  <dd className={cn("font-mono text-sm tabular-nums", throughput.recall_fail.count > 0 ? "text-error" : "text-foreground-emphasis")}>
                    {throughput.recall_fail.count}
                  </dd>
                </div>
              </dl>
            </div>
          </CardHeader>
          <CardContent>
            {totalOps === 0 ? (
              <p className="py-6 text-center text-sm text-foreground-muted">
                {t("过去 5min 无 append / recall 调用")}
              </p>
            ) : (
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                {/* 真实后端的 metrics.snapshot() 只回 {count, per_minute}，没有 timeline：
                    旧实现在这种情况下把整张卡 80% 的面积留成两个「过去 5min 无数据」。
                    有 timeline 就画热力图；没有就回落到每分钟速率（那是真有数据的）。 */}
                <div>
                  <p className="section-label mb-2">{t("append 写入")}</p>
                  {throughput.append_ok.timeline?.length ? (
                    <Heatmap
                      data={throughput.append_ok.timeline}
                      rows={5}
                      cols={12}
                      ariaLabel={t("过去 5 分钟 append 写入分布")}
                      cellClassName="bg-success"
                    />
                  ) : (
                    <p className="text-sm text-foreground-muted">
                      <span className="font-mono text-lg tabular-nums text-foreground-emphasis">
                        {throughput.append_ok.per_minute}
                      </span>{" "}
                      {t("次 / 分钟")}
                      <span className="block text-xs text-foreground-soft">
                        {t("后端未提供逐格分布")}
                      </span>
                    </p>
                  )}
                </div>
                <div>
                  <p className="section-label mb-2">{t("recall 检索")}</p>
                  {throughput.recall_ok.timeline?.length ? (
                    <Heatmap
                      data={throughput.recall_ok.timeline}
                      rows={5}
                      cols={12}
                      ariaLabel={t("过去 5 分钟 recall 检索分布")}
                      cellClassName="bg-info"
                    />
                  ) : (
                    <p className="text-sm text-foreground-muted">
                      <span className="font-mono text-lg tabular-nums text-foreground-emphasis">
                        {throughput.recall_ok.per_minute}
                      </span>{" "}
                      {t("次 / 分钟")}
                      <span className="block text-xs text-foreground-soft">
                        {t("后端未提供逐格分布")}
                      </span>
                    </p>
                  )}
                </div>
              </div>
            )}
          </CardContent>
        </Card>
      </div>

      {data.recent_audit_actions?.length ? (
        <Card variant="elevated" className="animate-editorial-fade-up" style={{ animationDelay: "280ms" }}>
          <CardHeader className="border-b border-border-muted pb-3">
            <div className="flex items-center justify-between">
              <CardTitle className="text-base">{t("最近治理动作")}</CardTitle>
              {/* min-h-11：旧实现是纯文本链接，实测 60.7×16px，触屏上点不准。 */}
              <AppLink
                to="/audit"
                search={{ action: "all" }}
                className="inline-flex min-h-11 items-center px-2 text-xs text-foreground-intense hover:underline"
              >
                {t("查看全部 →")}
              </AppLink>
            </div>
            <CardDescription className="flex items-center gap-2 text-body">
              Top-5
              <StaleIndicator updatedAt={dataUpdatedAt} prefix="更新于" />
            </CardDescription>
          </CardHeader>
          <CardContent className="p-0">
            <ol className="relative pl-6 pr-4">
              {data.recent_audit_actions.map((action, i) => {
                {/* 圆点用 bg-neutral（对卡面 10.30:1）；bg-neutral-strong 亮色实测
                    2.58:1，低于 WCAG 1.4.11 的 3:1（暗色同 token 7.45:1 达标）。 */}
                const tone = action.action === "delete" ? "bg-error" : action.action === "update" ? "bg-info" : "bg-neutral";
                const label =
                  action.action === "delete"
                    ? t("删除")
                    : action.action === "update"
                      ? t("更新")
                      : t("重建");
                return (
                  <li
                    key={action.audit_id}
                    className="relative flex items-center gap-3 py-3"
                  >
                    <div className="absolute -left-3.5 top-1/2 -translate-y-1/2 flex flex-col items-center">
                      <span className={cn("z-10 size-2.5 rounded-full ring-4 ring-background", tone)} />
                      {i < data.recent_audit_actions.length - 1 ? (
                        <span className="absolute top-2.5 h-[calc(100%+0.5rem)] w-px bg-border" />
                      ) : null}
                    </div>
                    <Badge variant={action.action === "delete" ? "error" : action.action === "update" ? "info" : "neutral"}>
                      {label}
                    </Badge>
                    <AppLink
                      to="/audit"
                      search={{ action: "all" }}
                      className="flex min-h-11 flex-1 items-center truncate font-mono text-xs text-foreground-emphasis hover:text-foreground-intense hover:underline"
                      title={action.target}
                    >
                      {truncateMiddle(action.target, 18, 6)}
                    </AppLink>
                    <span className="text-xs text-foreground-muted tabular-nums">
                      {action.created_at
                        ? new Date(action.created_at).toLocaleString(currentLocale(), {
                            month: "2-digit",
                            day: "2-digit",
                            hour: "2-digit",
                            minute: "2-digit",
                            hour12: false,
                          }).replace(/\//g, "-")
                        : "—"}
                    </span>
                  </li>
                );
              })}
            </ol>
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}
