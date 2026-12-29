/** P5 审计日志：Editorial Premium 时间轴视图。
 *
 * 每条记录是一条时间轴节点：左侧时间（竖向刻度） + 右侧操作内容（操作者/动作/目标/详情）。 */

import { useTranslation } from "react-i18next";
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearch } from "@tanstack/react-router";
import { AlertTriangle, ScrollText } from "lucide-react";
import { toast } from "sonner";
import { useAudit } from "@/api/queries";
import { PageHeader } from "@/components/page-header";
import { StaleIndicator } from "@/components/stale-indicator";
import { Skeleton, SkeletonLines } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/empty-state";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Badge } from "@/components/ui/badge";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { Info } from "lucide-react";
import { cn } from "@/lib/utils";
import { copyText, copyFailureMessage } from "@/lib/clipboard";
import { useDocumentTitle } from "@/lib/document-title";
import { currentLocale } from "@/lib/i18n";

const ACTION_OPTIONS = [
  { value: "all", label: "全部动作" },
  // 「写操作」聚合分面：旧实现的筛选只有 6 个单动作，没有「只看写操作」的入口。
  // 实测真实后端 168 条审计里 list=145 + source=14 = 94.6% 是读操作，
  // 写操作（delete/update/rebuild）常常一条都没有 —— 操作员真正要找的
  // 「谁改了数据」被埋在读噪音里。
  // 这个分面在前端聚合（见 filterByAction），不需要后端改白名单。
  { value: "write", label: "写操作" },
  { value: "delete", label: "删除" },
  { value: "update", label: "更新" },
  { value: "rebuild", label: "重建" },
  { value: "list", label: "读取" },
  { value: "source", label: "读原文" },
] as const;

const ACTION_LABELS: Record<string, string> = {
  delete: "删除",
  update: "更新",
  rebuild: "重建",
  list: "读取",
  source: "读原文",
  // memory.erase：擦除操作。后端 service.py 会写这个 action，但它不在后端
  // _AUDIT_ACTIONS 白名单里，所以旧实现直接显示裸英文（实测真实后端页面
  // 上出现「memory.erase」字样）。
  "memory.erase": "擦除",
};

const ACTION_TONE: Record<string, "error" | "info" | "neutral"> = {
  delete: "error",
  update: "info",
  rebuild: "neutral",
  list: "neutral",
  source: "neutral",
  "memory.erase": "error",
};

/** 写操作集合（治理动作，会改变数据）。 */
const WRITE_ACTIONS = new Set(["delete", "update", "rebuild", "memory.erase"]);

/**
 * 按 action 过滤审计条目。
 *
 * 「write」是前端聚合分面（后端白名单不支持它，传给后端会 400）。
 */
export function filterByAction<T extends { action: string }>(
  items: T[],
  action: string,
): T[] {
  if (!action || action === "all") return items;
  if (action === "write") return items.filter((item) => WRITE_ACTIONS.has(item.action));
  return items.filter((item) => item.action === action);
}

const PAGE_SIZE = 50;

function FieldHint({ text }: { text: string }) {
  const { t } = useTranslation();
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={t("字段说明")}
          className="touch-target inline-flex size-11 items-center justify-center rounded-full text-foreground-soft hover:text-foreground-emphasis hover:bg-background-muted transition-colors focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[var(--ring)]"
        >
          <Info aria-hidden="true" className="size-3" />
        </button>
      </TooltipTrigger>
      <TooltipContent className="max-w-xs">{t(text)}</TooltipContent>
    </Tooltip>
  );
}

function TimelineNode({
  createdAt,
  action,
  target,
  operator,
  detail,
  isLast,
}: {
  createdAt: string;
  action: string;
  target: string;
  operator: string;
  detail: Record<string, unknown>;
  isLast: boolean;
}) {
  const { t } = useTranslation();
  const tone = ACTION_TONE[action] ?? "neutral";
  const label = ACTION_LABELS[action] ? t(ACTION_LABELS[action]) : action;
  return (
    <li
      // 不逐条 stagger：实测「加载更多」后每条节点重放入场动画（30ms 步进、
      // 640ms 时长），新出现的行有近 0.6s 不可见。入场动画只留给路由切换。
      className="relative flex gap-4 pb-6"
    >
      {/* 左侧：时间 + 时间轴竖线 */}
      {/* 宽度用 px 而不是 Tailwind 的 w-20：w-20 = 5rem，**跟着根字号缩放** ——
          200% 根字号下时间列变成 160px，把右侧内容挤到只剩 78px，
          里面的徽章（89px）直接撑破视口 44px（整页横向溢出）。
          w-[80px] 是绝对值：1x 下与原来的 w-20 完全一样（80px），
          2x 下仍是 80px。
          min-w-max 给时间列一个下限：1x 下时间戳只有约 58px（不触发），
          2x 下约 112px（撑到内容所需宽度），内容列因此还剩 182px，
          徽章放得下。
          sm:w-20 不再需要 —— 宽屏上时间列本来就该跟着字号走（宽屏有空间）。*/}
      <div className="flex w-[80px] min-w-max shrink-0 flex-col items-end pt-0.5">
        <time className="font-mono text-xs tabular-nums text-foreground-emphasis" dateTime={createdAt}>
          {new Date(createdAt).toLocaleTimeString(currentLocale(), {
            hour: "2-digit",
            minute: "2-digit",
            second: "2-digit",
            hour12: false,
          })}
        </time>
        <time className="text-xs text-foreground-muted tabular-nums" dateTime={createdAt}>
          {new Date(createdAt).toLocaleDateString(currentLocale(), {
            month: "2-digit",
            day: "2-digit",
          })}
        </time>
      </div>
      {/* 中心：圆点 + 竖线 */}
      <div className="relative flex flex-col items-center">
        {/* 圆点用 bg-neutral 而非 bg-neutral-strong：亮色 --neutral-strong (#98a2b3)
            对卡面实测 2.51:1，低于 WCAG 1.4.11 的 3:1；--neutral (#364153) 对卡面
            10.30:1。暗色下 --neutral 是 #99a1af，同样达标。distribution-bars.tsx
            对分布条做过同样修正（条对轨道 2.09:1），时间轴圆点当时漏了。 */}
        <span
          className={cn(
            "z-10 mt-1.5 size-3 rounded-full ring-4 ring-background",
            tone === "error" && "bg-error",
            tone === "info" && "bg-info",
            tone === "neutral" && "bg-neutral",
          )}
        />
        {isLast ? null : (
          <span className="absolute top-4 h-full w-px bg-border" />
        )}
      </div>
      {/* 右侧：内容卡 */}
      <div className="flex-1 min-w-0">
        {/* 静态卡片不对指针有反应（F14）：旧实现带 hover:shadow-md，但卡本身不可点
            （实测 tabIndex=-1 / role=null）—— 悬停暗示「可点」却没有任何动作。
            card.tsx 的 elevated 已因此移除 hover，这里是漏掉的一处。 */}
        <div className="rounded-2xl border border-border bg-card p-4">
          <div className="flex flex-wrap items-center gap-2 mb-2">
          <Badge variant={tone as "error" | "info" | "neutral"}>
              {label}
            </Badge>
            {/* 说明性文字升正文 15px；时间戳 / 徽章 / 代码块保留 12px。 */}
            <span className="text-body text-foreground-muted">
              {t("由")}{" "}
              {/* inline-block：max-w-[16ch] 对 inline 元素不生效（max-width
                  不适用于非替换元素的 inline 盒），所以 truncate 也不会生效 ——
                  实测 200% 根字号下 admin@thinkback.io 撑到 right=637，
                  整页横向溢出 247px。改成 inline-block 后宽度约束才成立。
                  探针实测 390px 下该节点被截断（visibleW=144 / scrollW=162）
                  且 focusable=false：完整操作者没有任何可达入口。改成
                  break-all 换行显示 —— 完整值直接看得见，也不撑破窄列。 */}
              <span className="break-all font-mono text-foreground-emphasis">
                {operator}
              </span>{" "}
              {t("执行")}
            </span>
            <span className="ml-auto">
              <FieldHint text="审计日志是只读留痕，所有治理操作都会自动记录到这里，不可篡改。" />
            </span>
          </div>
          {/* min-h-11：复制目标是排查问题的高频操作，旧实现 `block` 无高度声明，
              实测 962×20px（390 视口 200×20px），远低于 44px 触达下限。Button 组件
              的 min-h-11 只覆盖走组件的按钮，这个自写按钮不在其内。 */}
          <button
            type="button"
            className="flex min-h-11 w-full items-center truncate text-left font-mono text-sm text-foreground-emphasis hover:text-foreground-intense hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
            title={t("{{target}}（点击复制）", { target })}
            aria-label={t("复制目标 ID {{target}}", { target })}
            onClick={() => {
              void copyText(target).then((outcome) => {
                if (outcome === "copied") toast.success(t("已复制目标 ID"));
                else toast.error(copyFailureMessage(outcome));
              });
            }}
          >
            {target}
          </button>
          {Object.keys(detail).length > 0 ? (
            <details className="mt-2 group">
              {/* min-h-11：旧实现只有 24px 高（实测 50 个 <summary> 全部
                  1154×24），远低于 44px 触达指引，且这是审计页唯一的详情入口。
                  inline-flex + items-center 让文字在 44px 盒里垂直居中。 */}
              <summary className="flex min-h-11 cursor-pointer items-center text-body text-foreground-muted hover:text-foreground-emphasis select-none">
                {t("详情")}{" "}
                <span className="text-foreground-soft">
                  {t("（{{count}} 字段）", { count: Object.keys(detail).length })}
                </span>
              </summary>
              <pre className="mt-2 max-h-60 overflow-auto rounded-lg bg-background-muted p-3 font-mono text-xs text-foreground-emphasis">
                {JSON.stringify(detail, null, 2)}
              </pre>
            </details>
          ) : null}
        </div>
      </div>
    </li>
  );
}

export function AuditPage() {
  const { t } = useTranslation();
  useDocumentTitle("审计日志");
  const navigate = useNavigate({ from: "/audit" });
  const search = useSearch({ from: "/audit" });
  // 类型由路由的 validateSearch 保证（见 main.tsx）：action 在白名单内。
  const [action, setAction] = useState(search.action);
  const [limit, setLimit] = useState(PAGE_SIZE);
  const { data, isPending, isError, error, isFetching, dataUpdatedAt, refetch } = useAudit({
    // 「write」是前端聚合分面，后端不认（传过去会 400），所以拉全量再本地筛。
    action: action === "all" || action === "write" ? undefined : action,
    limit,
  });
  // 本地聚合筛选：写操作分面在这里生效。
  const visibleItems = useMemo(() => filterByAction(data ?? [], action), [data, action]);
  // 旧实现在此调 useListKeyboardNavigation 拿 selectedIndex（用于节点高亮），但审计
  // 节点没有任何键盘行为 —— hook 只是无条件吞掉 j/k/方向键/空格。已移除。

  const isFull = (data?.length ?? 0) >= limit;

  // action 同步 URL（可深链 / 刷新保持）。旧实现不写 URL：切到「删除」后 URL
  // 仍是 ?action=all（实测），刷新即丢筛选。
  const lastUrlRef = useRef<string | null>(null);
  useEffect(() => {
    if (lastUrlRef.current === action) return;
    lastUrlRef.current = action;
    void navigate({ search: { action }, replace: true, resetScroll: false });
  }, [action, navigate]);

  return (
    <div className="space-y-6">
      <PageHeader
        title="审计日志"
        description="治理台操作留痕 · 只读不可篡改"
        actions={
          <div className="flex flex-wrap items-center gap-3">
            <StaleIndicator updatedAt={dataUpdatedAt} prefix="上次同步" />
            {/* Select 回传 string；选项集合与路由白名单同源（ACTION_OPTIONS），且 URL
                侧 validateSearch 会再夹一次。 */}
            <Select
              value={action}
              onValueChange={(value) => setAction(value as (typeof ACTION_OPTIONS)[number]["value"])}
            >
              <SelectTrigger className="w-40" aria-label={t("动作筛选")}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {ACTION_OPTIONS.map((opt) => (
                  <SelectItem key={opt.value} value={opt.value}>
                    {t(opt.label)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Button variant="outline" size="sm" onClick={() => refetch()}>
              {t("刷新")}
            </Button>
          </div>
        }
      />

      <section className="animate-editorial-fade-up flex flex-wrap items-baseline gap-3">
        <p className="section-label label-latin">FILTERED BY</p>
        <p className="text-sm text-foreground-emphasis">
          {action === "all"
            ? t("全部动作")
            : action === "write"
              ? t("写操作")
              : ACTION_LABELS[action]
                ? t(ACTION_LABELS[action])
                : action}
        </p>
      </section>

      <div className="editorial-rule" />

      {isError ? (
        <EmptyState
          variant="error"
          icon={AlertTriangle}
          title={t("无法加载审计日志")}
          description={t("请确认后端服务可达。")}
          detail={error instanceof Error ? error.message.slice(0, 240) : undefined}
          action={{ label: t("重试"), onClick: () => void refetch() }}
        />
      ) : isPending ? (
        <div aria-busy="true" className="space-y-4 pl-24">
          {Array.from({ length: 3 }).map((_, i) => (
            <div key={i} className="rounded-2xl border border-border bg-card p-4 space-y-2">
              <Skeleton className="h-4 w-1/4" />
              <SkeletonLines count={2} />
            </div>
          ))}
        </div>
      ) : visibleItems.length > 0 ? (
        <>
          <ol className="relative" aria-label={t("审计时间轴")}>
            {visibleItems.map((item, i) => (
              <TimelineNode
                key={item.audit_id}
                createdAt={item.created_at}
                action={item.action}
                target={item.target}
                operator={item.operator}
                detail={item.detail}
                isLast={i === visibleItems.length - 1}
              />
            ))}
          </ol>
          <div
            className="flex flex-wrap items-center justify-between gap-2 pl-24 text-xs text-foreground-muted"
            aria-live="polite"
          >
            <span>
              {t("已显示 {{count}} 条", { count: visibleItems.length })}
              {isFull ? t(" · 可能还有更多") : t(" · 已到底")}
            </span>
            <div className="flex items-center gap-3">
              {isFetching ? (
                <span className="text-foreground-soft">{t("加载中…")}</span>
              ) : null}
              {isFull ? (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setLimit((n) => n + 50)}
                  aria-label={t("加载更多审计记录")}
                >
                  {t("加载更多（+50）")}
                </Button>
              ) : null}
            </div>
          </div>
        </>
      ) : (
        <EmptyState
          icon={ScrollText}
          title={t("暂无审计记录")}
          description={t("该筛选条件下还没有任何操作记录。试试切换动作类型或扩大时间范围。")}
        />
      )}
    </div>
  );
}
