/** 集成页面：当前接入契约参考。
 *
 * 内网部署（决策 D10）：业务端点与管理端点都不做调用方鉴权，信任边界是
 * 网络边界（k8s NetworkPolicy 默认拒绝 + 服务不对公网暴露）。v1 公开 API
 * （API Key / Scope / X-Tenant-Id）已下线，本页是只读参考，没有任何写操作。
 *
 * 端点清单来源：src/thinkback/api/memory.py（prefix=/memory）、
 * src/thinkback/api/admin.py（prefix=/admin/api）、
 * src/thinkback/api/errors_standard.py（错误码）。
 */

import { useTranslation } from "react-i18next";
import { useState } from "react";
import {
  AlertTriangle,
  BookOpen,
  Check,
  Code2,
  Copy,
  Hash,
  ListChecks,
  Lock,
  ShieldCheck,
  Terminal,
  Zap,
} from "lucide-react";
import { toast } from "sonner";
import { PageHeader } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import { cn } from "@/lib/utils";
import { copyText, copyFailureMessage } from "@/lib/clipboard";
import { useDocumentTitle } from "@/lib/document-title";

type EndpointRow = {
  method: "GET" | "POST";
  path: string;
  desc: string;
};

/** 业务面：/v2/memory/*，内网直连，无调用方鉴权。 */
const BUSINESS_ENDPOINTS: EndpointRow[] = [
  { method: "POST", path: "/v2/memory/events", desc: "写入一条原始事件（event_id 即幂等锚点），触发 L1/L2 更新与 L3 沉淀" },
  { method: "POST", path: "/v2/memory/recall", desc: "按 user / session / query 召回 L1/L2/L3 记忆，返回降级状态与原因" },
  { method: "POST", path: "/v2/memory/update", desc: "编辑单条 ACTIVE 长期记忆，并把相关 L1/L2 置脏" },
  { method: "POST", path: "/v2/memory/delete", desc: "按单条 / 会话 / 用户全局范围删除记忆" },
  { method: "POST", path: "/v2/memory/suppress", desc: "逻辑下架：不再进入召回，原文与墓碑保留以供审计" },
  { method: "POST", path: "/v2/memory/erase", desc: "物理擦除 L1 轮次原文、L2 摘要正文、L3 索引与后端向量" },
  { method: "GET", path: "/v2/memory/types", desc: "列出该 namespace 下已注册的记忆类型与策略（TTL / 分类 / 冲突 / 召回预算）；接入方靠它在运行时知道能写哪些类型" },
  { method: "GET", path: "/v2/memory/items", desc: "列出可编辑 / 可删除的长期记忆（query: user_id 必填）" },
  { method: "GET", path: "/v2/memory/items/{memory_id}", desc: "查询单条长期记忆详情（query: user_id 必填）" },
  { method: "GET", path: "/v2/memory/tasks/{task_id}", desc: "查询后台任务终态（需要 user_id / namespace，只返回归属该用户的任务）" },
  { method: "GET", path: "/v2/memory/export", desc: "导出可离线核验的记忆谱系报告（策略版本、保留期摘要与擦除证明）" },
  { method: "GET", path: "/v2/memory/l3/background-status", desc: "L3 后台写队列状态：写模式 / 线程数 / 剩余容量" },
];

/** 管理面：/admin/api/*，内网直连，无调用方鉴权。 */
const ADMIN_ENDPOINTS: EndpointRow[] = [
  { method: "GET", path: "/admin/api/overview", desc: "总览聚合：状态计数、分布、5min 吞吐、Top-5 失败任务、最近审计" },
  { method: "GET", path: "/admin/api/tasks", desc: "任务列表：按状态 / 年龄过滤，分页" },
  { method: "GET", path: "/admin/api/memories", desc: "记忆检索：本地索引的多用户只读视图" },
  { method: "GET", path: "/admin/api/memories/{memory_id}/source", desc: "来源反链：记忆条目 + 指向的回合原文" },
  { method: "GET", path: "/admin/api/entity-edges", desc: "实体边：这条事实讲哪个实体（ADR-0042）" },
  { method: "POST", path: "/admin/api/delete", desc: "受控删除（幂等语义同业务路由）+ 审计留痕" },
  { method: "POST", path: "/admin/api/update", desc: "受控更新单条记忆 + 审计留痕（只记长度与指纹，不记正文）" },
  { method: "POST", path: "/admin/api/rebuild", desc: "触发 L2 / L3 重建 + 审计留痕" },
  { method: "GET", path: "/admin/api/audit", desc: "审计查询：created_at 倒序分页，只读；记录进哈希链，可用 /audit/verify 独立核验" },
  { method: "GET", path: "/admin/api/audit/verify", desc: "校验治理审计链：重算散列、检查衔接、与库外锚对照（无锚时结论是 unverifiable）" },
  { method: "POST", path: "/admin/api/maintenance/reclaim-orphan-tasks", desc: "维护：回收僵死的 running 任务为 failed" },
  { method: "GET", path: "/admin/api/health/detail", desc: "运行时身份：uptime、alembic head、连接池、关键开关" },
  { method: "GET", path: "/admin/api/config", desc: "运行配置只读视图（敏感值脱敏，不回明文）" },
  { method: "GET", path: "/admin/api/memory-types/validate", desc: "逐份试载 memory type profile 目录下的全部配置文件，返回每份的 ok / error（遮蔽关系不继承）" },
];

/** 错误码：src/thinkback/api/errors_standard.py 的 code_map + COMMON_ERROR_RESPONSES。 */
const ERROR_CODES = [
  { code: "TB-1001", http: 400, desc: "请求业务规则校验失败" },
  { code: "TB-1003", http: 403, desc: "fail-closed 拒绝（敏感内容策略拦截）" },
  { code: "TB-1004", http: 404, desc: "资源不存在（记忆 / 记忆项 / 任务）" },
  { code: "TB-1005", http: 409, desc: "冲突：幂等键复用不同请求体、擦除后重写同一轮次" },
  { code: "TB-1006", http: 422, desc: "请求体语义校验失败（字段缺失或类型错误）" },
  { code: "TB-1007", http: 429, desc: "限流：按客户端 IP 分桶，超限带 Retry-After" },
  { code: "TB-2001", http: 500, desc: "服务内部错误" },
  { code: "TB-2002", http: 502, desc: "上游依赖故障（Milvus / Mem0）" },
  { code: "TB-2003", http: 503, desc: "服务过载或依赖未就绪" },
];

const METHOD_TONE: Record<string, string> = {
  GET: "bg-info/10 text-info",
  POST: "bg-success/10 text-success",
};

const FACTS = [
  { icon: ShieldCheck, title: "业务面免鉴权", desc: "信任边界 = 网络边界" },
  { icon: Lock, title: "管理面免鉴权", desc: "同样只靠内网可达性" },
  { icon: Hash, title: "Idempotency-Key", desc: "仅写操作 · 24h 缓存" },
  { icon: AlertTriangle, title: "错误码 TB-1xxx", desc: "标准化错误响应" },
];

/** curl 示例的**注释**过翻译（英文界面不该漏中文），示例数据保持中文 ——
 * 那是「用户说的话」，不是界面文案。
 *
 * 写成函数而不是常量：常量在模块加载时就固定了语言，切语言不会重算。 */
function appendCurl(t: (key: string) => string): string {
  return `${t("# 写入一条事件（写操作，带幂等键）")}
curl -X POST https://thinkback.internal/v2/memory/events \\
  -H "Content-Type: application/json" \\
  -H "Idempotency-Key: idem_001" \\
  -d '{
    "request_id": "req_001",
    "user_id": "u_8421",
    "session_id": "s_001",
    "event": {
      "event_id": "e_001",
      "source": "chat_round",
      "role": "user",
      "payload": "我平时用 Neovim 写 Python。",
      "occurred_at": "2026-10-27T08:00:00Z"
    },
    "namespace": "thinkback"
  }'

${t("# 异步模式下返回 status=\"accepted\"，轮询任务取终态")}
curl -X GET "https://thinkback.internal/v2/memory/tasks/task_123?user_id=u_8421"`;
}

function recallCurl(t: (key: string) => string): string {
  return `${t("# 召回记忆（读操作：不带幂等键，不进幂等缓存）")}
curl -X POST https://thinkback.internal/v2/memory/recall \\
  -H "Content-Type: application/json" \\
  -d '{
    "user_id": "u_8421",
    "session_id": "s_001",
    "query": "用户偏好什么编辑器？",
    "l3_limit": 5,
    "namespace": "thinkback"
  }'`;
}

function adminCurl(t: (key: string) => string): string {
  return `${t("# 管理面：内网直连，无鉴权头")}
curl -X GET https://thinkback.internal/admin/api/overview`;
}

function CopyButton({ text, label = "已复制" }: { text: string; label?: string }) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      onClick={() => {
        void copyText(text).then((outcome) => {
          if (outcome !== "copied") {
            toast.error(copyFailureMessage(outcome));
            return;
          }
          setCopied(true);
          toast.success(t(label));
          setTimeout(() => setCopied(false), 1500);
        });
      }}
      // 旧实现只有 26px 高（px-2 py-1 + 10px 字号），远低于 44px 触达指引。
      className="inline-flex min-h-11 items-center gap-1.5 rounded-md border border-border-strong bg-background px-3 font-mono text-xs text-foreground-emphasis hover:bg-background-muted transition-colors"
      aria-label={t("复制代码")}
    >
      {copied ? <Check aria-hidden="true" className="size-3 text-success" /> : <Copy aria-hidden="true" className="size-3 text-foreground-soft" />}
      copy
    </button>
  );
}

function EndpointTable({
  rows,
  authNote,
  caption,
}: {
  rows: EndpointRow[];
  authNote: string;
  /** 表格的可访问名称（旧实现没有 <caption>，读屏只报「表格」）。 */
  caption: string;
}) {
  const { t } = useTranslation();
  return (
    <Card className="border-border-muted overflow-hidden p-0">
      {/* 滚动容器必须可聚焦：旧实现 tabindex=null，窄屏下键盘滚不动表格（实测）。
          role=region + aria-label 让读屏知道这是一个可滚区域。
          max-h + overflow-auto：只 overflow-x-auto 时容器纵向不滚，thead 的
          sticky top-0 不会粘住（实测）；加高度上限后表头随纵向滚动固定。 */}
      <div className="max-h-[70vh] min-w-0 overflow-auto" tabIndex={0} role="region" aria-label={caption}>
        <table className="w-full text-sm">
          <caption className="sr-only">{caption}</caption>
          <thead className="sticky top-0 z-10 bg-background-subtle">
            <tr className="border-b border-border-muted">
              {/* 表头是中文：uppercase 对汉字无效，tracking-wider 会把汉字拉散
                  （实测 0.96px）。拉丁表头才用 .label-latin。 */}
              <th scope="col" className="min-w-[4.5rem] whitespace-nowrap px-4 py-2.5 text-left text-xs font-medium text-foreground-muted">{t("方法")}</th>
              <th scope="col" className="whitespace-nowrap px-4 py-2.5 text-left text-xs font-medium text-foreground-muted">{t("路径")}</th>
              <th scope="col" className="min-w-[12rem] whitespace-nowrap px-4 py-2.5 text-left text-xs font-medium text-foreground-muted">{t("说明")}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((ep) => (
              <tr key={ep.method + ep.path} className="border-b border-border-muted last:border-0">
                <td className="whitespace-nowrap px-4 py-2.5">
                  <span className={cn("rounded-md px-2 py-0.5 font-mono text-xs font-medium", METHOD_TONE[ep.method])}>
                    {ep.method}
                  </span>
                </td>
                {/* 路径不折行：/v2/memory/l3/background-status 这类长串在 390px 会被
                    折成两行（实测 180px 宽、2 行）。不折行后由外层容器横向滚动。 */}
                <td className="whitespace-nowrap px-4 py-2.5">
                  <code className="font-mono text-xs text-foreground-intense">{ep.path}</code>
                </td>
                <td className="px-4 py-2.5 text-foreground-muted">{t(ep.desc)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="border-t border-border-muted bg-background-subtle px-4 py-2 text-body text-foreground-muted">
        {t(authNote)}
      </p>
    </Card>
  );
}

function CodeBlock({ title, code }: { title: string; code: string }) {
  const { t } = useTranslation();
  return (
    <Card className="border-border-muted">
      <CardContent className="space-y-3 p-4">
        <div className="flex items-center justify-between gap-3">
          <p className="flex items-center gap-2 text-sm font-medium text-foreground-emphasis">
            <Terminal className="size-4" /> {t(title)}
          </p>
          <CopyButton text={code} />
        </div>
        <div
          className="min-w-0 overflow-x-auto rounded-xl bg-foreground-intense p-4 font-mono text-xs text-background"
          tabIndex={0}
          role="region"
          aria-label={t("{{title}} 代码示例", { title: t(title) })}
        >
          <pre className="whitespace-pre">{code}</pre>
        </div>
      </CardContent>
    </Card>
  );
}

export function IntegrationPage() {
  const { t } = useTranslation();
  useDocumentTitle("接入协议");
  return (
    <div className="space-y-6">
      <PageHeader
        title="接入协议"
        description="业务面 /v2/memory/* · 管理面 /admin/api/* · 内网部署，全部端点免鉴权"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="info">{t("业务面免鉴权")}</Badge>
            <Badge variant="info">{t("管理面免鉴权")}</Badge>
          </div>
        }
      />

      {/* 信任边界 —— 先说清楚「谁能调」。
          不用卡片：三段连续叙述属于同一段内容，卡片边框不传达层级，只增加视觉噪声
          （DESIGN.md：卡片只在「浮起」表达层级时用）。 */}
      <section className="space-y-3">
        <h2 className="flex items-center gap-2 text-base font-semibold">
          <ShieldCheck className="size-4" /> {t("信任边界")}
        </h2>
        <div className="space-y-3 text-sm leading-relaxed text-foreground-muted">
          <p>
            {t(
              "业务端点 {{path}} 不做调用方鉴权：没有 API Key、没有 Scope、没有 {{tenant}}。服务假定调用方位于受控内网，信任边界就是网络边界（k8s NetworkPolicy 默认拒绝 + 服务不对公网暴露）。",
              { path: "/v2/memory/*", tenant: "X-Tenant-Id" },
            )}
          </p>
          <p>
            {t(
              "管理端点 {{path}} 同样不做调用方鉴权：没有 Bearer token，也没有 fail-closed 的 503。它能删任意用户全部记忆、触发重建，因此必须由网络边界兜住。",
              { path: "/admin/api/*" },
            )}
          </p>
          <p>
            {t(
              "v1 公开 API（{{path}}、API Key、Scope、租户头）已下线，本页只描述当前契约，不提供任何写操作。",
              { path: "/v1/memory/*" },
            )}
          </p>
        </div>
      </section>

      {/* 协议概览四卡的标题与说明是正文（text-body 15px）；表头 / 徽章 / 代码块
          仍保留 12px —— 那些是真元数据。 */}
      <section className="animate-editorial-fade-up">
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          {FACTS.map((item) => (
            <div
              key={item.title}
              className="flex items-center gap-2 rounded-lg border border-border-muted bg-background-subtle/40 px-3 py-2"
            >
              <item.icon className="size-3.5 shrink-0 text-foreground-emphasis" aria-hidden="true" />
              <div className="min-w-0">
                <p className="truncate text-body font-medium text-foreground-intense">
                  {t(item.title)}
                </p>
                <p className="truncate text-xs text-foreground-muted">{t(item.desc)}</p>
              </div>
            </div>
          ))}
        </div>
      </section>

      <div className="editorial-rule" />

      {/* 业务端点 */}
      <section className="space-y-3">
        <h2 className="flex items-center gap-2 text-base font-semibold">
          <BookOpen className="size-4" /> {t("业务端点")}
          <span className="text-sm font-normal text-foreground-muted">
            ({BUSINESS_ENDPOINTS.length})
          </span>
        </h2>
        <EndpointTable
          rows={BUSINESS_ENDPOINTS}
          caption={t("业务端点清单（{{count}} 个）", {
            count: BUSINESS_ENDPOINTS.length,
          })}
          authNote="鉴权：无。业务面不做调用方鉴权，靠内网可达性约束调用方。"
        />
      </section>

      <div className="editorial-rule" />

      {/* 管理端点 */}
      <section className="space-y-3">
        <h2 className="flex items-center gap-2 text-base font-semibold">
          <ListChecks className="size-4" /> {t("管理端点")}
          <span className="text-sm font-normal text-foreground-muted">
            ({ADMIN_ENDPOINTS.length})
          </span>
        </h2>
        <EndpointTable
          rows={ADMIN_ENDPOINTS}
          caption={t("管理端点清单（{{count}} 个）", { count: ADMIN_ENDPOINTS.length })}
          authNote="鉴权：无。管理面同样只靠内网可达性约束调用方。"
        />
      </section>

      <div className="editorial-rule" />

      {/* 写入语义：6 条平级并列的独立条目，用单列 divide-y 清单而不是 2 列卡片。
          旧实现每张卡里只有一句说明，套 rounded-2xl 边框 + 阴影 —— 那个信息密度下
          卡片边框不传达层级，只增视觉噪声（DESIGN.md：卡片只在「浮起」表达层级时用）。
          单列比 2 列更能表达「清单」而非「并列模块」，长文本也好读。 */}
      <section className="space-y-3">
        <h2 className="flex items-center gap-2 text-base font-semibold">
          <Zap className="size-4" /> {t("写入语义与幂等")}
        </h2>
        <dl className="divide-y divide-border-muted border-y border-border-muted">
          <div className="flex flex-col gap-1 py-4 sm:flex-row sm:gap-6">
            <dt className="section-label break-words sm:w-56 sm:shrink-0 sm:pt-0.5">
              {t("异步写入（默认）")}
            </dt>
            <dd className="min-w-0 break-words text-sm leading-relaxed text-foreground-muted">
              <code className="break-words font-mono text-foreground-emphasis">POST /v2/memory/events</code>{" "}
              {t("返回")}{" "}
              <code className="font-mono text-foreground-emphasis">status="accepted"</code>
              {t("，L3 抽取在后台执行。轮询")}{" "}
              {/* break-words 而不是 break-all：路径是一个不可拆的 token
                  （GET /v2/memory/tasks/{task_id}），break-all 会从中间劈开
                  —— 实测 right=536，整页横向溢出 146px。break-words 在
                  空格处断（"GET " 与路径），路径本身保持完整可读。
                  表头与表格列仍用 whitespace-nowrap（表格有自己的滚动容器，
                  那是 WCAG 1.4.10 允许的例外）。 */}
              <code className="break-words font-mono text-foreground-emphasis">
                {"GET /v2/memory/tasks/{task_id}"}
              </code>{" "}
              {t("取终态：completed / failed / dead_letter。")}
            </dd>
          </div>
          <div className="flex flex-col gap-1 py-4 sm:flex-row sm:gap-6">
            <dt className="section-label break-words sm:w-56 sm:shrink-0 sm:pt-0.5">
              {t("同步写入（memory_l3_write_mode=sync）")}
            </dt>
            <dd className="min-w-0 break-words text-sm leading-relaxed text-foreground-muted">
              {t("返回")}{" "}
              <code className="font-mono text-foreground-emphasis">status="completed"</code>
              {t("，L3 已落盘，无需再轮询任务。其余状态（already_done / running / failed）按响应体")}
              <code className="font-mono">status</code> {t("字段判断。")}
            </dd>
          </div>
          <div className="flex flex-col gap-1 py-4 sm:flex-row sm:gap-6">
            <dt className="section-label break-words sm:w-56 sm:shrink-0 sm:pt-0.5">
              {t("Idempotency-Key（仅写操作）")}
            </dt>
            <dd className="min-w-0 break-words text-sm leading-relaxed text-foreground-muted">
              {t(
                "只对 /v2/memory/* 的写操作生效，缓存 24h：同 key 同 body 回放上次响应（带 X-Idempotent-Replay），同 key 不同 body → 409。/v2/memory/recall 是读路径，不进缓存，也不接受幂等键。",
              )}
            </dd>
          </div>
          <div className="flex flex-col gap-1 py-4 sm:flex-row sm:gap-6">
            <dt className="section-label break-words sm:w-56 sm:shrink-0 sm:pt-0.5">
              {t("擦除后不可重写")}
            </dt>
            <dd className="min-w-0 break-words text-sm leading-relaxed text-foreground-muted">
              {t("某轮被")} <code className="font-mono text-foreground-emphasis">erase</code>{" "}
              {t("物理擦除后，重放同一")} <code className="font-mono">round_id</code>{" "}
              {t("会返回 409（TB-1005，round_id conflict）——调用方必须换一个新的")}{" "}
              <code className="font-mono">round_id</code>
              {t("。")}
            </dd>
          </div>
          <div className="flex flex-col gap-1 py-4 sm:flex-row sm:gap-6">
            <dt className="section-label break-words sm:w-56 sm:shrink-0 sm:pt-0.5">{t("限流（429）")}</dt>
            <dd className="min-w-0 break-words text-sm leading-relaxed text-foreground-muted">
              {t("业务面按客户端 IP 分桶：600 请求/分钟、突发 50。超限返回 429（TB-1007）并带")}{" "}
              <code className="font-mono">Retry-After</code> {t("头，调用方应退避重试。")}
            </dd>
          </div>
          <div className="flex flex-col gap-1 py-4 sm:flex-row sm:gap-6">
            <dt className="section-label break-words sm:w-56 sm:shrink-0 sm:pt-0.5">
              {t("业务级幂等键 operation_id")}
            </dt>
            <dd className="min-w-0 break-words text-sm leading-relaxed text-foreground-muted">
              {t("删除 / 下架 / 擦除 / 编辑 / 重建在请求体里带")}{" "}
              <code className="font-mono text-foreground-emphasis">operation_id</code>
              {t("，同一 operation_id 的重复提交会合并到同一个后台任务，与 Idempotency-Key 是两套机制。")}
            </dd>
          </div>
        </dl>
      </section>

      <div className="editorial-rule" />

      {/* Quick Start */}
      <section className="space-y-3">
        <h2 className="flex items-center gap-2 text-base font-semibold">
          <Code2 className="size-4" /> Quick Start
        </h2>
        <div className="space-y-3">
          <CodeBlock title="写入一条事件" code={appendCurl(t)} />
          <CodeBlock title="召回相关记忆" code={recallCurl(t)} />
          <CodeBlock title="调用管理端点" code={adminCurl(t)} />
        </div>
        {/* break-words：这段正文含长英文标识符
            （event[event_id, source, role, payload, occurred_at]），在 200%
            根字号下不换行会把页面撑出横向滚动条（实测 scrollWidth 564 >
            clientWidth 326，整页 sw=596 > 390）。 */}
        <p className="break-words text-body text-foreground-muted">
          {t(
            "必填字段：request_id、user_id、session_id、event[event_id, source, role, payload, occurred_at]；namespace、memory_type 与 metadata 可选。event_id 即幂等锚点，必须全局唯一。完整 schema 见",
          )}{" "}
          <code className="font-mono">src/thinkback/memory/schemas.py</code>
          {t("，接口文档见")}{" "}
          <code className="font-mono">/docs</code>
          {t("。")}
        </p>
      </section>

      <div className="editorial-rule" />

      {/* 错误码 */}
      <section className="space-y-3">
        <h2 className="flex items-center gap-2 text-base font-semibold">
          <AlertTriangle className="size-4" /> {t("错误码")}
        </h2>
        <Card className="border-border-muted overflow-hidden p-0">
          <div className="max-h-[70vh] min-w-0 overflow-auto" tabIndex={0} role="region" aria-label={t("标准化错误码")}>
            <table className="w-full text-sm">
              <caption className="sr-only">
                {t("标准化错误码：错误码 / HTTP 状态 / 语义")}
              </caption>
              <thead className="sticky top-0 z-10 bg-background-subtle">
                <tr className="border-b border-border-muted">
                  <th scope="col" className="min-w-[5.5rem] whitespace-nowrap px-4 py-2.5 text-left text-xs font-medium text-foreground-muted">{t("错误码")}</th>
                  <th scope="col" className="min-w-[4rem] whitespace-nowrap px-4 py-2.5 text-left text-xs font-medium label-latin text-foreground-muted">HTTP</th>
                  <th scope="col" className="min-w-[12rem] whitespace-nowrap px-4 py-2.5 text-left text-xs font-medium text-foreground-muted">{t("语义")}</th>
                </tr>
              </thead>
              <tbody>
                {ERROR_CODES.map((e) => (
                  <tr key={e.code} className="border-b border-border-muted last:border-0">
                    <td className="whitespace-nowrap px-4 py-2.5">
                      <code className="font-mono text-xs font-medium text-foreground-intense">{e.code}</code>
                    </td>
                    <td className="whitespace-nowrap px-4 py-2.5 font-mono text-xs tabular-nums text-foreground-muted">{e.http}</td>
                    <td className="px-4 py-2.5 text-foreground-muted">{t(e.desc)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      </section>
    </div>
  );
}
