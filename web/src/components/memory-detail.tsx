/** 记忆详情抽屉：概要 / 来源反链 / 操作 三个 tab。
 *
 * 从 pages/memories.tsx 抽出（原文件 894 行，超出项目 500 行约定）。
 * `HighlightedText` 与 `Field` 是本抽屉的私有子组件，不对外导出。
 *
 * 来源反链是这一块的核心价值：L3 抽取的记忆 → journal 原文对照，人工核验「有源」。
 * 注意高亮是**最长公共片段的近似匹配**，不是精确引用（见 lib/highlight.ts）。
 */

import { useTranslation } from "react-i18next";
import { useMemo } from "react";
import { AlertTriangle, Info } from "lucide-react";
import { toast } from "sonner";
import { useMemorySource } from "@/api/queries";
import type { AdminMemoryItem } from "@/api/client";
import { Alert, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import {
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { StatusBadge } from "@/components/status-badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { EvidenceChain } from "@/components/evidence-chain";
import { findHighlightSegments } from "@/lib/highlight";
import { cn, formatTime } from "@/lib/utils";
import { AppLink } from "@/components/app-link";

function HighlightedText({
  content,
  memoryText,
}: {
  content: string;
  memoryText: string;
}) {
  const segments = useMemo(
    () => findHighlightSegments(content, memoryText),
    [content, memoryText],
  );
  return (
    <>
      {segments.map((segment, index) =>
        segment.kind === "match" ? (
          <mark
            key={index}
            // 旧实现用 bg-warning-soft（橙）：「被引用的原文」与「警告」撞色 ——
            // 来源反链里的高亮不是告警。这里改用中性底 + 下划线，不占用任何状态色。
            className="rounded-sm bg-background-strong px-0.5 font-medium text-foreground-intense underline decoration-border-emphasis decoration-1 underline-offset-2"
          >
            {segment.value}
          </mark>
        ) : (
          <span key={index}>{segment.value}</span>
        ),
      )}
    </>
  );
}

function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: React.ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="flex items-center gap-1 text-xs text-foreground-muted">
        <span>{t(label)}</span>
        {hint ? (
          <Tooltip>
            <TooltipTrigger asChild>
              <button
                type="button"
                aria-label={t("{{label}} 字段说明", { label: t(label) })}
                className="touch-target inline-flex size-11 items-center justify-center rounded-full text-foreground-soft hover:text-foreground-emphasis hover:bg-background-muted transition-colors focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[var(--ring)]"
              >
                <Info aria-hidden="true" className="size-3" />
              </button>
            </TooltipTrigger>
            <TooltipContent>{t(hint)}</TooltipContent>
          </Tooltip>
        ) : null}
      </dt>
      <dd className="min-w-0 overflow-hidden text-sm text-foreground-emphasis">{children}</dd>
    </div>
  );
}

export function MemoryDetail({ memory }: { memory: AdminMemoryItem }) {
  const { t } = useTranslation();
  const source = useMemorySource(memory.memory_id);
  // TTL 是否已过。后端有意保留过期条目以便事后查看与擦除（状态不会自动变
  // DELETED），所以「已过期但状态仍是有效」是需要人能看出来的情形。
  const expired = memory.expires_at ? new Date(memory.expires_at).getTime() < Date.now() : false;
  return (
    <div className="flex h-full flex-col overflow-hidden">
      <SheetHeader className="space-y-3 border-b border-border-muted p-8 pb-6">
        <p className="section-label label-latin">MEMORY · {memory.memory_id.slice(-3)}</p>
        <SheetTitle className="text-3xl font-semibold leading-tight">
          {memory.memory_text}
        </SheetTitle>
        <SheetDescription className="font-mono text-sm">
          {memory.user_id} · {memory.memory_scope_id}
        </SheetDescription>
      </SheetHeader>
      <Tabs defaultValue="summary" className="flex min-h-0 flex-1 flex-col">
        <TabsList className="mx-8 mt-4 w-fit">
          <TabsTrigger value="summary">{t("概要")}</TabsTrigger>
          <TabsTrigger value="source">{t("来源反链")}</TabsTrigger>
          <TabsTrigger value="ops">{t("操作")}</TabsTrigger>
        </TabsList>
        <div className="min-h-0 flex-1 overflow-y-auto p-8">
          <TabsContent value="summary" className="mt-0 space-y-4">
            <dl className="grid grid-cols-2 gap-3">
              <Field
                label="状态"
                hint="记忆当前是否在用。有效=正常使用；已取代=被新版本替换但仍可查；已删除=软删除（可恢复）；已抑制=被人工标记不可检索。"
              >
                <StatusBadge status={memory.memory_status} />
              </Field>
              <Field
                label="冲突槽位"
                hint="同一类偏好在系统里的归类位置（如 dietary=饮食偏好）。冲突时新记忆会替换槽位里的旧记忆，旧记忆自动标为已取代。"
              >
                {memory.conflict_slot ?? "—"}
              </Field>
              <Field
                label="记忆分类"
                hint="记忆的类型标签，如 preference=偏好、fact=事实、person=人物、event=事件。"
              >
                {memory.memory_type ?? "—"}
              </Field>
              <Field
                label="敏感等级"
                hint="数据合规等级：普通=一般信息；个人=可识别到个人；敏感=健康/财务等；受限=最高保护，默认不可召回。"
              >
                {memory.data_classification}
              </Field>
              <Field
                label="生效时刻"
                hint="从这一刻起这条记忆被系统视为有效；在此之前的相关事实以新记忆为准。"
              >
                {formatTime(memory.valid_at)}
              </Field>
              <Field
                label="失效时刻"
                hint="从这一刻起这条记忆不再被召回（但仍可查）；为空表示永久有效。"
              >
                {formatTime(memory.invalid_at)}
              </Field>
              {/* 到期时刻：后端一直返回 expires_at（schemas.py 的
                  AdminMemoryItem.expires_at），但旧实现的前端类型里没这个字段，
                  于是从不展示 —— 治理人员看不到一条记忆什么时候过期，也看不到
                  「TTL 已过但状态仍是 ACTIVE」的情况（后端有意保留过期条目
                  以便查看与擦除，状态不会自动变 DELETED）。 */}
              <Field
                label="到期时刻"
                hint="TTL 到期时刻；为空表示永不过期。已过期时状态不会自动变成已删除（便于事后查看与擦除），需要自己判断是否仍然有效。"
              >
                <span className={cn(expired && "text-warning")}>
                  {formatTime(memory.expires_at)}
                  {expired ? t("（已过期）") : ""}
                </span>
              </Field>
              <Field
                label="最近召回"
                hint="最近一次被模型在生成回复时引用到此记忆的本地时间。"
              >
                {formatTime(memory.last_recalled_at)}
              </Field>
              <Field
                label="召回次数"
                hint="累计被模型在生成回复时引用的次数；数字越大说明这条记忆越关键。"
              >
                {memory.recall_count}
              </Field>
              <Field
                label="后端记忆 ID"
                hint="存储层（Milvus / Postgres）里的真实 ID；治理台 ID 仅是前端展示用，后端 ID 才是持久化键。"
              >
                <span className="font-mono text-xs break-all">{memory.backend_memory_id}</span>
              </Field>
              <Field
                label="来源回合数"
                hint="生成这条记忆时引用的对话轮数；≥1 表明有 journal 原文可追溯（来源反链 tab 可看）。"
              >
                {memory.source_refs.length}
              </Field>
            </dl>
            <div>
              <h3 className="mb-1 text-xs text-foreground-muted">{t("记忆文本")}</h3>
              <p className="rounded-lg bg-background-muted p-3 text-sm text-foreground-emphasis">
                {memory.memory_text}
              </p>
            </div>
          </TabsContent>

          <TabsContent value="source" className="mt-0 space-y-4">
            {source.isPending ? (
              <div aria-busy="true" className="space-y-2">
                <Skeleton className="h-16" />
                <Skeleton className="h-16" />
              </div>
            ) : source.isError ? (
              <Alert variant="destructive">
                <AlertTriangle aria-hidden="true" />
                <AlertTitle>{t("无法加载来源回合")}</AlertTitle>
              </Alert>
            ) : !source.data || source.data.rounds.length === 0 ? (
              <p className="py-6 text-center text-sm text-foreground-muted">
                {t("无 journal 原文反链（可能来自本地槽位回填或历史数据）")}
              </p>
            ) : (
              <>
                {/* 证据链光路（ADR-0039 §8.3）：方向是信息（结论指向依据），
                    所以静止态也保留箭头。 */}
                <EvidenceChain sourceCount={source.data.rounds.length} />
                {source.data.rounds.map((round) => (
                <Card key={round.round_id} className="border-border-muted">
                  <CardContent className="space-y-2 p-3">
                    <p className="flex flex-wrap items-center gap-2 text-xs text-foreground-muted">
                      <span className="font-mono">{round.round_id}</span>
                      {round.session_id ? (
                        <span>{t(" 会话 {{session}}", { session: round.session_id })}</span>
                      ) : null}
                      <span>{formatTime(round.source_timestamp)}</span>
                    </p>
                    {round.messages.map((message, index) => (
                      <div
                        key={message.message_id ?? index}
                        className={
                          message.role === "assistant"
                            ? "ml-6 rounded-lg bg-background-muted p-2 text-sm"
                            : "mr-6 rounded-lg border border-border-muted p-2 text-sm"
                        }
                      >
                        <p
                          className={
                            message.role === "assistant"
                              ? "mb-0.5 text-xs font-medium text-foreground-muted"
                              : "mb-0.5 text-xs font-medium text-info"
                          }
                        >
                          {message.role === "assistant" ? t("助手") : t("用户")}
                        </p>
                        <p>
                          <HighlightedText
                            content={message.content ?? ""}
                            memoryText={memory.memory_text}
                          />
                        </p>
                      </div>
                    ))}
                  </CardContent>
                </Card>
                ))}
              </>
            )}
          </TabsContent>

          <TabsContent value="ops" className="mt-0 space-y-3">
            <p className="text-sm text-foreground-muted">
              {t("治理操作（删除 / 更新）在治理操作台执行，操作将记录审计。")}
            </p>
            <Button asChild variant="outline" size="sm">
              <AppLink
                to="/govern"
                search={{
                  memory_id: memory.memory_id,
                  user_id: memory.user_id,
                  tab: "delete",
                }}
              >
                {t("前往治理操作台处理此记忆")}
              </AppLink>
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                void navigator.clipboard?.writeText(memory.memory_id).then(
                  () => {
                    toast.success(t("已复制记忆 ID"));
                  },
                  () => {
                    toast.error(t("复制失败：浏览器拒绝访问剪贴板"));
                  },
                );
              }}
            >
              {t("复制记忆 ID")}
            </Button>
          </TabsContent>
        </div>
      </Tabs>
    </div>
  );
}

