/** P6 系统配置：Editorial Premium 重做。
 *
 * 分组 key-value + 敏感值脱敏 + 搜索；含 secret 标记（URL/TOKEN/KEY/PASSWORD/SECRET 关键词）。 */

import { useTranslation } from "react-i18next";
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearch } from "@tanstack/react-router";
import { AlertTriangle, Check, Lock, Search, SearchX } from "lucide-react";
import { toast } from "sonner";
import { useConfig } from "@/api/queries";
import { PageHeader } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { SkeletonLines } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/empty-state";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { Info } from "lucide-react";
import { cn } from "@/lib/utils";
import { copyText, copyFailureMessage } from "@/lib/clipboard";
import { useDocumentTitle } from "@/lib/document-title";

const GROUP_LABELS: Record<string, string> = {
  app: "应用标识",
  postgres: "PostgreSQL",
  database: "数据库",
  grpc: "gRPC",
  memory: "记忆引擎",
  l2: "L2 摘要",
  l3: "L3 后台写",
  decay: "遗忘衰减",
  task: "任务治理",
  admin: "治理台",
  milvus: "Milvus",
  api: "API 工作池",
  log: "日志",
  otel: "可观测",
};

const GROUP_COLORS: Record<string, string> = {
  app: "bg-violet",
  postgres: "bg-info",
  database: "bg-info",
  grpc: "bg-success",
  memory: "bg-warning",
  l2: "bg-violet",
  l3: "bg-info",
  decay: "bg-warning",
  task: "bg-success",
  admin: "bg-error",
  milvus: "bg-info",
  api: "bg-success",
  log: "bg-neutral",
  otel: "bg-violet",
  general: "bg-neutral",
};

const GROUP_ALIASES: Record<string, string> = {
  postgres: "数据库 database pg",
  database: "数据库 database",
  milvus: "向量库 向量 milvus",
  memory: "记忆 memory",
  task: "任务 task",
  admin: "治理台 管理 admin",
  grpc: "通信 grpc",
  otel: "监控 链路 otel",
  log: "日志 log",
  api: "接口 api",
};

/**
 * 敏感字段关键词（大写不敏感）。
 *
 * 必须与后端 `admin.py` 的 `_SENSITIVE_MARKERS` 对齐：
 * `("password", "token", "secret", "key", "url")`。
 *
 * 旧实现漏了 `url`：后端已把 `raw_database_url`（内含密码）、`milvus_url`、
 * `memory_llm_base_url` 等掩成 `***`，但前端不给它们 SECRET 徽章 —— 运维看到
 * 一个没有标记的 `***` 值，无法判断它是被掩蔽了还是配置里真的就是三个星号。
 * `credential` 保留：后端没有但多一个只影响徽章显示，不会泄密（值已被掩）。
 */
const SECRET_PATTERNS = [/password/i, /secret/i, /token/i, /key/i, /credential/i, /url/i];

/** 后端掩码占位符：值为它时一律视为敏感（不依赖名字推断）。 */
const MASKED_VALUE = "***";

function isSecret(name: string, value: unknown): boolean {
  if (SECRET_PATTERNS.some((re) => re.test(name))) return true;
  // 名字不在白名单但值已被后端掩码：仍标为敏感，避免「*** 无徽章」的不一致。
  return value === MASKED_VALUE;
}

function groupOf(name: string): string {
  const head = name.split("_", 1)[0].toLowerCase();
  return GROUP_LABELS[head] ? head : "general";
}

function renderValue(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "boolean") return value ? "true" : "false";
  return String(value);
}

function CopyButton({ text, label }: { text: string; label?: string }) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  // 值可能被截断（max-w-[32ch] + truncate）。截断只影响视觉，DOM 里仍是全文
  // （可读屏读到、可复制、可 find-in-page），但**人眼**看不到 —— 完整值必须
  // 另有入口。旧实现只有 title，而 title 键盘与触屏都够不着：探针实测
  // （390px）：config 页 10 个被截断的节点 focusable=false、hasTitle=false，
  // 完整值没有任何可达入口。
  //
  // 这里把 Tooltip 的触发器放在**截断文本本身**上，但用可聚焦的元素承载：
  // Radix 的 TooltipTrigger asChild 需要能接 ref 与事件的元素，<span> 不可
  // 聚焦（仓库已有同类教训：audit.tsx 的 FieldHint 把 TooltipTrigger 从
  // <span> 换成真 <button>）。
  const mayClip = text.length > 32;
  const copyButton = (
    <button
      type="button"
      // 旧实现只有 20px 高（实测），远低于 44px 触达指引。用 min-h-11 扩热区，
      // 负 margin 抵消占位不撑开行高。
      // 值本身是正文 15px（text-body）；旧实现 text-xs 让 65 行配置全是 12px ——
      // 实测 config 页 203/243 个文字节点（84%）是 12px，其中 65 项各 3 个节点
      // （名 + 值 + copy）= 195。copy 提示与徽章保留 12px（真元数据）。
      className="-my-2 inline-flex min-h-11 max-w-full items-center gap-1.5 rounded-md px-1.5 font-mono text-body text-foreground-emphasis hover:bg-background-muted focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[var(--ring)] transition-colors"
      title={t("{{value}}（点击复制）", { value: text })}
      // title 不能当唯一可访问名称（axe: label-title-only）。给读屏一个真名字。
      aria-label={t("复制{{label}}的值 {{value}}", {
        label: label ? ` ${t(label)}` : "",
        value: text,
      })}
      onClick={() => {
        void copyText(text).then((outcome) => {
          if (outcome !== "copied") {
            toast.error(copyFailureMessage(outcome));
            return;
          }
          setCopied(true);
          toast.success(label ? t("已复制 {{label}}", { label: t(label) }) : t("已复制"));
          setTimeout(() => setCopied(false), 1500);
        });
      }}
    >
      <span className="min-w-0 max-w-[32ch] truncate">{text}</span>
      {copied ? (
        <Check aria-hidden="true" className="size-3 shrink-0 text-success" />
      ) : (
        <span aria-hidden="true" className="shrink-0 text-foreground-soft text-xs">copy</span>
      )}
    </button>
  );
  if (!mayClip) return copyButton;
  return (
    <Tooltip>
      {/* 触发器是按钮本体（asChild 传下去）：焦点落在按钮上时 Tooltip 打开 ——
          键盘与触屏都够得着完整值。触发器若包 <span>，焦点永远不会落在它上面
          （span 不可聚焦），Tooltip 就只在鼠标 hover 时出现。 */}
      <TooltipTrigger asChild>{copyButton}</TooltipTrigger>
      <TooltipContent className="max-w-xs break-all">{text}</TooltipContent>
    </Tooltip>
  );
}

export function ConfigPage() {
  const { t } = useTranslation();
  useDocumentTitle("系统配置");
  const navigate = useNavigate({ from: "/config" });
  const search = useSearch({ from: "/config" });
  const { data, isPending, isError, error, refetch } = useConfig();
  const [searchInput, setSearchInput] = useState(search.q);

  // q 同步 URL（可深链 / 刷新保持）。旧实现不写 URL：搜「数据库」后 URL 仍是 ?q=
  // （实测），刷新即丢搜索词。
  //
  // 防抖 300ms：旧实现每次击键都调一次 navigate(replace:true)，每次都产生一次
  // replaceState + 路由更新。实测 14 次采样中位数 33ms、最差 51ms —— 本轮没有
  // 复现之前记录的 151ms（那是不同采样口径），但「每击键一次历史写入」本身
  // 就不该发生：连续输入 8 个字会往历史里塞 8 条记录。
  // 过滤本身保持同步：过滤的是本地数组，延迟会让输入框看起来滞后。
  const lastUrlRef = useRef<string | null>(null);
  useEffect(() => {
    if (lastUrlRef.current === searchInput) return;
    lastUrlRef.current = searchInput;
    const timer = window.setTimeout(() => {
      void navigate({ search: { q: searchInput }, replace: true, resetScroll: false });
    }, 300);
    return () => window.clearTimeout(timer);
  }, [searchInput, navigate]);

  const groups = useMemo(() => {
    if (!data) return [];
    const needle = searchInput.trim().toLowerCase();
    const bucket = new Map<string, Array<{ name: string; value: unknown; secret: boolean }>>();
    for (const field of data.fields) {
      const group = groupOf(field.name);
      const secret = isSecret(field.name, field.value);
      if (
        needle &&
        !field.name.toLowerCase().includes(needle) &&
        !renderValue(field.value).toLowerCase().includes(needle) &&
        !(GROUP_LABELS[group] ?? "").toLowerCase().includes(needle) &&
        // 分组名也按当前语言匹配：英文界面下敲 "database" 得命中，
        // 中文界面下敲「数据库」也得命中（别名表是数据，不进词表）。
        !(GROUP_LABELS[group] ? t(GROUP_LABELS[group]).toLowerCase() : "").includes(needle) &&
        !(GROUP_ALIASES[group] ?? "").toLowerCase().includes(needle)
      ) {
        continue;
      }
      bucket.set(group, [
        ...(bucket.get(group) ?? []),
        { name: field.name, value: field.value, secret },
      ]);
    }
    // 按项数降序（同项数按分组名字母序，保持稳定）。
    //
    // 旧实现只按 localeCompare 字母序，两列等高网格里就出现「日志」卡 2037px 高
    // 只装 1 项、卡内 1863px（91%）空白，而相邻「应用标识」卡仅 224px —— 滚动时
    // 右列长时间空白，读者会以为页面没加载完。项数多的在前，两列高度自然接近。
    return Array.from(bucket.entries()).sort(
      ([a, fa], [b, fb]) => fb.length - fa.length || a.localeCompare(b),
    );
  }, [data, searchInput]);

  return (
    <div className="space-y-6">
      <PageHeader
        title="系统配置"
        description="运行时只读视图 · 敏感值已脱敏（本端点不回明文）"
        actions={
          data ? (
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="text-foreground-muted">{t("环境")}</span>
              <Badge variant="secondary" className="font-mono">
                {data.environment}
              </Badge>
            </div>
          ) : undefined
        }
      />

      {/* 搜索 + 别名提示 */}
      <section className="animate-editorial-fade-up space-y-3">
        <div className="relative max-w-md">
          <Search
            aria-hidden="true"
            className="pointer-events-none absolute left-4 top-1/2 size-4 -translate-y-1/2 text-foreground-muted"
          />
          <label className="sr-only" htmlFor="config-search">
            {t("搜索配置项")}
          </label>
          <Input
            id="config-search"
            className="pl-11 h-11 rounded-xl"
            placeholder={t("搜索配置项名称 / 别名（如「数据库」「向量库」)…")}
            value={searchInput}
            onChange={(event) => setSearchInput(event.target.value)}
            aria-describedby="config-search-hint"
          />
        </div>
        <p id="config-search-hint" className="flex items-center gap-1.5 text-body text-foreground-muted">
          <Info aria-hidden="true" className="size-3" />
          {t("提示：支持中英文搜索 + 分组别名。例如搜「数据库」命中 PostgreSQL，搜「向量库」命中 Milvus。")}
        </p>
      </section>

      <div className="editorial-rule" />

      {isError ? (
        <EmptyState
          variant="error"
          icon={AlertTriangle}
          title={t("无法加载配置")}
          description={t("请确认后端服务可达。")}
          detail={error instanceof Error ? error.message.slice(0, 240) : undefined}
          action={{ label: t("重试"), onClick: () => void refetch() }}
        />
      ) : isPending ? (
        <div aria-busy="true" className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {Array.from({ length: 4 }).map((_, i) => (
            <Card key={i} className="border-border">
              <CardHeader className="border-b border-border-muted pb-3">
                <SkeletonLines count={1} />
              </CardHeader>
              <CardContent className="space-y-2">
                <SkeletonLines count={4} gap={1} />
              </CardContent>
            </Card>
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {groups.map(([group, fields]) => (
            <Card key={group} variant="elevated" className="animate-editorial-fade-up">
              <CardHeader>
                <div className="flex items-center gap-2">
                  <span
                    className={cn("size-2 rounded-full", GROUP_COLORS[group] ?? "bg-neutral")}
                    aria-hidden="true"
                  />
                  <CardTitle className="text-base">
                    {GROUP_LABELS[group] ? t(GROUP_LABELS[group]) : t("其他")}
                  </CardTitle>
                </div>
                {/* 数字列等宽：项数在多列卡片里上下对齐，比例数字跳动更难读。 */}
                <CardDescription className="tabular-nums">
                  {t("{{count}} 项", { count: fields.length })}
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-0">
                <dl>
                  {fields.map((field) => (
                    <div
                      key={field.name}
                      className="flex items-center justify-between gap-3 overflow-hidden border-b border-border-muted py-2.5 last:border-0"
                    >
                      <dt className="flex min-w-0 shrink items-center gap-1.5 font-mono text-body text-foreground-muted">
                        {/* 字段名**不截断**：截断只影响视觉，完整名仍在 DOM 里
                            （读屏 / 复制 / find-in-page 都拿得到），但人眼看不到 ——
                            而配置项名就是这一行要读的内容。与其加一个「点了没动作」
                            的按钮（仓库 F14 明确反对悬停暗示可点却无动作），不如
                            让它换行显示：break-words 允许长标识符在必要时断行，
                            不会撑破窄列（实测 390px 下 MEMORY_P0_SLOTS 等 5 个
                            字段名被截断）。 */}
                        <span className="min-w-0 break-words">{field.name}</span>
                        {field.secret ? (
                          <Tooltip>
                            {/* 旧实现的 TooltipTrigger 包的是 <span>（实测 tabindex=null），
                                键盘与触屏拿不到说明。改成真 button + 44px 热区。 */}
                            <TooltipTrigger asChild>
                              <button
                                type="button"
                                aria-label={t("敏感字段 {{name}}：值已脱敏，不回明文", {
                                  name: field.name,
                                })}
                                className="touch-target inline-flex size-11 items-center justify-center rounded-full text-warning focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[var(--ring)]"
                              >
                                <span className="inline-flex items-center gap-0.5 rounded-md bg-warning-soft px-1 py-0.5 text-xs font-medium text-warning">
                                  <Lock aria-hidden="true" className="size-2.5" />
                                  SECRET
                                </span>
                              </button>
                            </TooltipTrigger>
                            <TooltipContent className="max-w-xs">
                              {t("敏感字段：值已脱敏，不回明文。")}
                            </TooltipContent>
                          </Tooltip>
                        ) : null}
                      </dt>
                      {/* overflow-hidden 从这个 <dd> 上移走了。
                          它原来在这里是为了让里面的值文本能截断，但代价是
                          **把按钮的焦点环整个裁掉**：按钮用 `-my-2` 撑到
                          44px 高（触达指引），而这个 <dd> 只有 28px 高，
                          裁剪区上下各差 8px —— outline 画在元素外侧 3px
                          处（2px 宽 + 1px offset），**100% 落在裁剪区之外**。
                          结果：Tab 到「复制」按钮时，键盘用户完全看不到
                          焦点在哪（实测聚焦前后只有 1px 边缘变化，
                          指示色 rgb(241,240,239) 对白底 1.14:1）。

                          截断现在由按钮内部的 <span class="min-w-0 ... truncate">
                          自己负责 —— 它有 min-w-0，在 flex 里能收缩并省略号，
                          不需要祖先提供 overflow-hidden。 */}
                      <dd className="flex min-w-0 shrink items-center gap-2">
                        <CopyButton
                          text={renderValue(field.value)}
                          label="配置项"
                        />
                      </dd>
                    </div>
                  ))}
                </dl>
              </CardContent>
            </Card>
          ))}
          {groups.length === 0 ? (
            <div className="lg:col-span-2">
              <EmptyState
                icon={SearchX}
                title={t("没有匹配的配置项")}
                description={t("试试别的搜索词，或用别名（如「数据库」命中 PostgreSQL、「向量库」命中 Milvus)。")}
              />
            </div>
          ) : null}
        </div>
      )}
    </div>
  );
}
