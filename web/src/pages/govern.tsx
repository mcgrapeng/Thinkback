/** P4 治理操作台：Editorial Premium 重做。
 *
 * 3 个操作（删除/更新/重建）各一张 elevated 卡，字段 label 在上、控件在下。
 * 删除要求复述 user_id(sc=all)；所有操作经 AlertDialog 二次确认。
 * 操作中按钮 disabled + 骨架占位，toast 含\"查看任务\"跳转。
 */

import { useTranslation } from "react-i18next";
import { useEffect, useRef, useState } from "react";
import { useNavigate, useSearch } from "@tanstack/react-router";
import { useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ShieldAlert, Trash2, Wrench, RefreshCw } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/api/client";
import { PageHeader } from "@/components/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { useIsMobile } from "@/lib/use-is-mobile";
import {
  nextOperationKey,
  operationFingerprint,
  type OperationKeyState,
} from "@/lib/operation-key";
import {
  errorDetail,
  FormField,
  OPERATION_KIND_META,
  type PendingOp,
} from "@/components/govern-parts";
import { cn } from "@/lib/utils";
import { AppLink } from "@/components/app-link";
import { useDocumentTitle } from "@/lib/document-title";

export function GovernPage() {
  const { t } = useTranslation();
  // 与侧栏 label / H1 同名（实测不一致：H1 改为「治理操作」后这里仍写「治理操作台」，
  // 浏览器标签与页内标题叫同一个页面两个名字）。
  useDocumentTitle("治理操作");
  const navigate = useNavigate({ from: "/govern" });
  // 类型由路由的 validateSearch 保证（见 main.tsx）。
  const search = useSearch({ from: "/govern" });
  const isMobile = useIsMobile();

  const [activeTab, setActiveTab] = useState<"delete" | "update" | "rebuild">(search.tab);

  const [deleteForm, setDeleteForm] = useState({
    user_id: search.user_id,
    scope: "memory",
    memory_id: search.memory_id,
    session_id: "",
    operation_id: "",
  });
  const [updateForm, setUpdateForm] = useState({
    user_id: search.user_id,
    memory_id: search.memory_id,
    content: "",
    operation_id: "",
  });
  const [rebuildForm, setRebuildForm] = useState({
    user_id: "",
    session_id: "",
    operation_id: "",
    rebuild_l2: true,
    rebuild_l3: true,
  });
  const [confirmText, setConfirmText] = useState("");
  const [pending, setPending] = useState<PendingOp | null>(null);
  const [running, setRunning] = useState(false);
  // 在途闩锁：ref 不等 React 提交，同一 tick 内多次调用也能拦住。
  // 见 runOp 的注释。
  const inFlightRef = useRef(false);
  // 在途操作的名字：runOp 会清掉 pending（对话框已卸载），但提示语要告诉
  // 用户「正在提交什么」，所以在发起时记一份。
  const pendingTitleRef = useRef<string | null>(null);

  // 幂等键状态（每个操作一份）：同一份表单内容重复提交拿到同一个键，
  // 内容变了才换新键。见 lib/operation-key.ts 的说明。
  const [opKeys, setOpKeys] = useState<{
    delete: OperationKeyState | null;
    update: OperationKeyState | null;
    rebuild: OperationKeyState | null;
  }>({ delete: null, update: null, rebuild: null });

  const queryClient = useQueryClient();
  const lastUrlRef = useRef<{ memory_id: string; user_id: string; tab: string } | null>(null);

  // tab + 表单字段同步 URL（可分享、可深链）。resetScroll: false：同页 search
  // 变化不该让 router 滚到顶。
  //
  // 旧实现只同步 tab，且用 `search.memory_id / search.user_id`（从 URL 读）——
  // 编辑表单后 URL 不变，复制 URL 新开得到的是旧值（实测：改完 u_new/m_new，
  // 复制 URL 新开仍是 u_old/m_old），而 memory-detail 的「前往治理台处理此记忆」
  // 正是靠 URL 传值，契约直接失效。
  useEffect(() => {
    const next = {
      memory_id:
        activeTab === "delete"
          ? deleteForm.memory_id
          : activeTab === "update"
            ? updateForm.memory_id
            : search.memory_id,
      user_id:
        activeTab === "delete"
          ? deleteForm.user_id
          : activeTab === "update"
            ? updateForm.user_id
            : rebuildForm.user_id,
      tab: activeTab,
    };
    const last = lastUrlRef.current;
    if (
      last &&
      last.memory_id === next.memory_id &&
      last.user_id === next.user_id &&
      last.tab === next.tab
    ) {
      return;
    }
    lastUrlRef.current = next;
    void navigate({ search: next, replace: true, resetScroll: false });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    activeTab,
    deleteForm.memory_id,
    deleteForm.user_id,
    updateForm.memory_id,
    updateForm.user_id,
    rebuildForm.user_id,
  ]);

  const request_id = () =>
    // randomUUID 而不是 Date.now()：Date.now() 是毫秒精度，同一 tick 内的多次
    // 调用会拿到同一个值（实测：同一 tick 连点 3 次，request_id 出现
    // admin-1797486511982 / ...983 / ...983 —— 两个请求撞同一个 id）。
    // request_id 是后端去重的依据，撞了就等于两个不同操作共享一把钥匙。
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `admin-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;

  /** 取（或生成）某个操作的幂等键，并把新状态写回 state。 */
  const takeOperationKey = (
    kind: "delete" | "update" | "rebuild",
    explicit: string,
    fingerprint: string,
  ): string => {
    const { key, state } = nextOperationKey(explicit, `admin-${kind.slice(0, 3)}`, fingerprint, opKeys[kind]);
    setOpKeys((prev) => ({ ...prev, [kind]: state }));
    return key;
  };

  const deleteIsAll = deleteForm.scope === "all";
  const deleteReady =
    deleteForm.user_id.trim().length > 0 &&
    ((deleteForm.scope === "memory" && deleteForm.memory_id.trim().length > 0) ||
      (deleteForm.scope === "session" && deleteForm.session_id.trim().length > 0) ||
      deleteIsAll) &&
    (!deleteIsAll || confirmText === deleteForm.user_id);

  const updateReady =
    updateForm.user_id.trim().length > 0 &&
    updateForm.memory_id.trim().length > 0 &&
    updateForm.content.trim().length > 0;

  const rebuildReady = rebuildForm.user_id.trim().length > 0;

  const runOp = async (op: PendingOp) => {
    // 在途闩锁（ref 而非 state）：state 更新要等 React 提交，而同一 tick 内的
    // 多次调用会读到过期的 state 闭包。实测：同一 tick 连点 3 次「确认执行」
    // → 发出 3 个 POST、3 个不同 operation_id（见下）。
    //
    // 为什么会有这个窗口：AlertDialogAction 在 Radix 里就是 DialogPrimitive.Close
    // （已核对 node_modules/@radix-ui/react-alert-dialog/dist/index.mjs:85），
    // 点击即同步卸载对话框；而 runOp 是 async，setRunning(true) 只翻转 state，
    // 同一 tick 内再次调用时 state 还没提交，if (running) return 守不住。
    // ref 闩锁不等 React 提交，同步生效。
    if (inFlightRef.current) return;
    inFlightRef.current = true;
    pendingTitleRef.current = op.title;
    setRunning(true);
    try {
      const result = (await op.run()) as { task_id?: string };
      const taskId = result?.task_id;
      // 提交成功后让任务 / 总览缓存失效：旧实现不 invalidate，toast 的「查看任务」
      // 跳过去看不到刚提交的任务（实测：提交后 refetch 0 次，列表里没有新 task）。
      void queryClient.invalidateQueries({ queryKey: ["admin", "tasks"] });
      void queryClient.invalidateQueries({ queryKey: ["admin", "overview"] });
      void queryClient.invalidateQueries({ queryKey: ["admin", "audit"] });
      // 记忆列表也要失效：治理改了记忆，但 /memories 的缓存不失效，用户回到
      // 记忆浏览器看到的仍是旧列表（实测：提交删除后 /admin/api/memories 请求
      // 计数不变；staleTime 15s 内回去拿到的是旧数据）。
      void queryClient.invalidateQueries({ queryKey: ["admin", "memories"] });
      toast.success(t("{{title}} 已提交", { title: op.title }), {
        description: taskId
          ? t("任务 {{id}} · 后台执行中", { id: taskId })
          : t("已进入后台任务队列"),
        action: taskId
          ? {
              label: t("查看任务"),
              onClick: () => navigate({ to: "/tasks", search: { tab: "all" } }),
            }
          : undefined,
        duration: 6000,
      });
    } catch (error) {
      toast.error(t("{{title}} 失败", { title: op.title }), {
        description: errorDetail(error),
        duration: 8000,
      });
    } finally {
      inFlightRef.current = false;
      pendingTitleRef.current = null;
      setRunning(false);
      setPending(null);
      setConfirmText("");
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="治理操作"
        description="危险区 · 所有操作记录审计 · 不可逆操作要求复述确认"
      />

      {/* 在途指示：必须放在对话框**外面**。
          AlertDialogAction 在 Radix 里就是 DialogPrimitive.Close（已核对
          node_modules/@radix-ui/react-alert-dialog/dist/index.mjs:85），
          点击即同步卸载对话框 —— 对话框里的「提交中…」来不及被看见。
          旧实现的骨架条件 `running && pending?.kind === ...` 因此永远不成立：
          finally 里 setPending(null) 把 pending 清了，而对话框早已卸载。
          实测：3s 慢后端下，dialog 已关、按钮 disabled，但 shimmer=0、
          aria-busy=0、aria-live 为空 —— 用户只看到一个不动的 disabled 按钮，
          没有任何解释。
          现在指示器挂在页面层（对话框外），随 runOp 的 running 状态出现。 */}
      {running ? (
        <div
          role="status"
          aria-live="polite"
          aria-busy="true"
          className="flex items-center gap-3 rounded-2xl border border-info/30 bg-info-soft px-4 py-3 animate-editorial-fade-up"
        >
          <Skeleton aria-hidden="true" className="size-4 rounded-sm" />
          <p className="text-sm text-foreground-intense">
            {t("正在提交「{{title}}」· 请勿重复提交", {
              title: pendingTitleRef.current ?? t("操作"),
            })}
          </p>
        </div>
      ) : null}

      {isMobile ? (
        <div className="flex items-start gap-3 rounded-2xl border border-warning-strong/30 bg-warning-soft p-4 animate-editorial-fade-up">
          <ShieldAlert aria-hidden="true" className="mt-0.5 size-5 shrink-0 text-warning" />
          <div>
            <p className="text-sm font-medium text-foreground-intense">
              {t("移动端仅可查看")}
            </p>
            <p className="mt-0.5 text-body text-foreground-muted">
              {t("治理操作请在桌面端执行")}
            </p>
          </div>
        </div>
      ) : null}

      {/* 操作选择：role="group" + aria-pressed，不是 tablist。
          三个表单是并列的危险操作，不是「同一内容的不同视图」；tab 语义会暗示
          tabpanel（实测无 aria-controls / 无 tabpanel / 方向键不动）。 */}
      <div
        className="flex flex-wrap items-center gap-2 sm:gap-3"
        role="group"
        aria-label={t("治理操作类型")}
      >
        <p className="section-label label-latin mr-2" aria-hidden="true">
          OPERATION
        </p>
        {(["delete", "update", "rebuild"] as const).map((kind) => {
          const meta = OPERATION_KIND_META[kind];
          const active = activeTab === kind;
          return (
            <button
              key={kind}
              type="button"
              aria-pressed={active}
              onClick={() => setActiveTab(kind)}
              className={cn(
                "flex min-h-11 items-center gap-2 rounded-xl border px-4 text-sm font-medium transition-colors",
                active
                  ? "border-foreground-intense text-foreground-intense bg-background"
                  // border-border-strong 而不是 border-border：--border（#ebe7df on
                  // #fdfcf8 = 1.20:1）只负责层级分隔，可交互部件边界需 ≥3:1
                  // （WCAG 1.4.11）。三页筛选 chip 同修，见 data-viz-contrast.test.ts。
                  : "border-border-strong text-foreground-muted hover:text-foreground-emphasis hover:bg-background-muted",
                active && "shadow-[inset_0_-1px_0_0_var(--foreground-intense)]",
              )}
            >
              <meta.icon aria-hidden="true" className="size-3.5" />
              {meta.label}
            </button>
          );
        })}
      </div>

      <div className="editorial-rule" />

      {/* ── 删除（危险操作） ─────────────────────────────── */}
      {activeTab === "delete" ? (
        <Card variant="elevated" className="max-w-2xl animate-editorial-fade-up border-l-[3px] border-l-error">
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base">
              <Trash2 aria-hidden="true" className="size-4 text-error" />
              {t("删除记忆")}
            </CardTitle>
            <CardDescription>
              {t("按范围删除指定用户的记忆并留下删除屏障；用户全局删除不可逆。")}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <FormField
                label="用户 ID"
                htmlFor="del-user"
                hint="要操作的目标用户唯一标识。"
              >
                <Input
                  id="del-user"
                  value={deleteForm.user_id}
                  onChange={(event) =>
                    setDeleteForm({ ...deleteForm, user_id: event.target.value })
                  }
                />
              </FormField>
              <FormField
                label="删除范围"
                htmlFor="del-scope"
                hint="单条=精准删除一条记忆；会话=删一个 session 的所有记忆；用户全局=删该用户所有记忆且不可逆。"
              >
                <Select
                  value={deleteForm.scope}
                  onValueChange={(value) =>
                    setDeleteForm({ ...deleteForm, scope: value })
                  }
                >
                  <SelectTrigger id="del-scope">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="memory">{t("单条记忆")}</SelectItem>
                    <SelectItem value="session">{t("整个会话")}</SelectItem>
                    <SelectItem value="all">{t("用户全局（不可逆）")}</SelectItem>
                  </SelectContent>
                </Select>
              </FormField>
            </div>

            {deleteForm.scope === "memory" ? (
              <FormField
                label="记忆 ID"
                htmlFor="del-memory"
                hint="从记忆浏览器可复制；模糊匹配将精确到单条。"
              >
                <Input
                  id="del-memory"
                  className="font-mono"
                  value={deleteForm.memory_id}
                  onChange={(event) =>
                    setDeleteForm({ ...deleteForm, memory_id: event.target.value })
                  }
                />
              </FormField>
            ) : null}
            {deleteForm.scope === "session" ? (
              <FormField label="会话 ID" htmlFor="del-session">
                <Input
                  id="del-session"
                  value={deleteForm.session_id}
                  onChange={(event) =>
                    setDeleteForm({ ...deleteForm, session_id: event.target.value })
                  }
                />
              </FormField>
            ) : null}
            {deleteIsAll ? (
              <div className="rounded-2xl border border-error-strong/40 bg-error-soft/30 p-4 space-y-2">
                {/* 复述不匹配要**明说**（DESIGN.md：「label 在上、error 在下」）：旧实现只靠
                    submit disabled，实测 fill 错误值时 aria-invalid=null、无任何错误文案、
                    submit 无 title —— 用户不知道为什么点不动，而这是全台最危险的操作。 */}
                {(() => {
                  const mismatch =
                    confirmText.trim().length > 0 &&
                    deleteForm.user_id.trim().length > 0 &&
                    confirmText !== deleteForm.user_id;
                  return (
                    <FormField
                      label="复述该用户 ID 以确认（不可逆操作）"
                      htmlFor="del-confirm"
                      hint={t("输入 {{user}} 后按钮才会启用。", {
                        user: deleteForm.user_id || t("用户 ID"),
                      })}
                      error={mismatch ? t("与上方用户 ID 不一致，请重新输入。") : undefined}
                    >
                      <Input
                        id="del-confirm"
                        className="font-mono"
                        value={confirmText}
                        aria-invalid={mismatch || undefined}
                        aria-describedby={mismatch ? "del-confirm-error" : undefined}
                        onChange={(event) => setConfirmText(event.target.value)}
                      />
                    </FormField>
                  );
                })()}
                <p className="flex items-center gap-1.5 text-xs text-error">
                  <AlertTriangle aria-hidden="true" className="size-3.5" />
                  {t("用户全局删除将抹除该用户全部记忆，且审计记录中标记为不可恢复。")}
                </p>
              </div>
            ) : null}
            <FormField
              label="操作 ID"
              htmlFor="del-op"
              hint="幂等键。同一份表单内容重复提交会复用同一个任务不会重复执行；改内容才换新键。留空自动生成。"
            >
              <Input
                id="del-op"
                value={deleteForm.operation_id}
                onChange={(event) =>
                  setDeleteForm({ ...deleteForm, operation_id: event.target.value })
                }
              />
            </FormField>
          </CardContent>
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border p-5">
            <p className="text-body text-foreground-muted">
              {t("执行后进入后台任务队列，结果可在任务监控页跟踪。")}
            </p>
            <Button
              variant="destructive"
              disabled={!deleteReady || isMobile || running}
              onClick={() =>
                setPending({
                  kind: "delete",
                  title: t("删除"),
                  description: deleteIsAll
                    ? t("将删除 {{user}} 的全部记忆并留下删除屏障，操作不可逆。", {
                        user: deleteForm.user_id,
                      })
                    : t("将对 {{user}} 执行 {{scope}}删除。", {
                        user: deleteForm.user_id,
                        scope: deleteForm.scope === "memory" ? t("单条") : t("会话"),
                      }),
                  run: () =>
                    api.deleteMemory({
                      request_id: request_id(),
                      user_id: deleteForm.user_id.trim(),
                      scope: deleteForm.scope,
                      // 同一份表单内容重复提交 → 同一个幂等键（真正的幂等）。
                      // 旧实现是 `${prefix}-${Date.now()}`：连点两次发两个不同的键，
                      // 后端按 operation_id 合并任务，于是两次都真执行。
                      operation_id: takeOperationKey(
                        "delete",
                        deleteForm.operation_id,
                        operationFingerprint([
                          deleteForm.user_id.trim(),
                          deleteForm.scope,
                          deleteForm.scope === "memory" ? deleteForm.memory_id.trim() : undefined,
                          deleteForm.scope === "session" ? deleteForm.session_id.trim() : undefined,
                        ]),
                      ),
                      memory_id:
                        deleteForm.scope === "memory" ? deleteForm.memory_id.trim() : undefined,
                      session_id:
                        deleteForm.scope === "session"
                          ? deleteForm.session_id.trim()
                          : undefined,
                    }),
                })
              }
            >
              {running ? (
                <Skeleton aria-hidden="true" className="size-4 rounded-sm" />
              ) : null}
              {t("执行删除")}
            </Button>
          </div>
        </Card>
      ) : null}

      {/* ── 更新 ─────────────────────────────────────────── */}
      {activeTab === "update" ? (
        <Card variant="elevated" className="max-w-2xl animate-editorial-fade-up border-l-[3px] border-l-info">
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base">
              <Wrench aria-hidden="true" className="size-4 text-info" />
              {t("更新记忆正文")}
            </CardTitle>
            <CardDescription>
              {t("覆写指定记忆的文本内容，原内容进入审计留痕。")}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <FormField label="用户 ID" htmlFor="upd-user" hint="目标用户 ID。">
                <Input
                  id="upd-user"
                  value={updateForm.user_id}
                  onChange={(event) =>
                    setUpdateForm({ ...updateForm, user_id: event.target.value })
                  }
                />
              </FormField>
              <FormField
                label="记忆 ID"
                htmlFor="upd-memory"
                hint="要覆写的记忆 ID。"
              >
                <Input
                  id="upd-memory"
                  className="font-mono"
                  value={updateForm.memory_id}
                  onChange={(event) =>
                    setUpdateForm({ ...updateForm, memory_id: event.target.value })
                  }
                />
              </FormField>
            </div>
            <FormField
              label="新的记忆正文"
              htmlFor="upd-content"
              hint="将完整替换原内容；原内容会进审计可恢复。"
            >
              <Textarea
                id="upd-content"
                value={updateForm.content}
                onChange={(event) =>
                  setUpdateForm({ ...updateForm, content: event.target.value })
                }
              />
            </FormField>
            <FormField
              label="操作 ID"
              htmlFor="upd-op"
              hint="幂等键。同一份表单内容重复提交会复用同一个任务；留空自动生成。"
            >
              <Input
                id="upd-op"
                value={updateForm.operation_id}
                onChange={(event) =>
                  setUpdateForm({ ...updateForm, operation_id: event.target.value })
                }
              />
            </FormField>
          </CardContent>
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border p-5">
            <p className="text-body text-foreground-muted">
              {t("执行后进入后台任务队列，结果可在任务监控页跟踪。")}
            </p>
            <Button
              disabled={!updateReady || isMobile || running}
              onClick={() =>
                setPending({
                  kind: "update",
                  title: t("更新"),
                  description: t("将更新记忆 {{id}} 的正文。", {
                    id: updateForm.memory_id,
                  }),
                  run: () =>
                    api.updateMemory({
                      request_id: request_id(),
                      user_id: updateForm.user_id.trim(),
                      memory_id: updateForm.memory_id.trim(),
                      content: updateForm.content.trim(),
                      operation_id: takeOperationKey(
                        "update",
                        updateForm.operation_id,
                        operationFingerprint([
                          updateForm.user_id.trim(),
                          updateForm.memory_id.trim(),
                          updateForm.content.trim(),
                        ]),
                      ),
                    }),
                })
              }
            >
              {running ? (
                <Skeleton aria-hidden="true" className="size-4 rounded-sm" />
              ) : null}
              {t("执行更新")}
            </Button>
          </div>
        </Card>
      ) : null}

      {/* ── 重建 ───────────────────────────────────────────
          左边框用 border-l-neutral 而不是 border-l-neutral-strong：
          亮色下 --neutral-strong (#98a2b3) 对卡面只有 2.51:1，低于
          WCAG 1.4.11 的 3:1（非文字对比）。--neutral (#364153) 对卡面 10.30:1。
          这个左边框是装饰性的（卡片标题已说明是「重建」），但装饰在
          高对比偏好下也不该消失 —— 一律用达标的档位。 */}
      {activeTab === "rebuild" ? (
        <Card variant="elevated" className="max-w-2xl animate-editorial-fade-up border-l-[3px] border-l-neutral">
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base">
              <RefreshCw aria-hidden="true" className="size-4 text-neutral" />
              {t("重建记忆索引")}
            </CardTitle>
            <CardDescription>
              {t("从 journal 原文重放，重建 L2 摘要与 L3 长期索引。")}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <FormField label="用户 ID" htmlFor="rb-user" hint="目标用户 ID。">
                <Input
                  id="rb-user"
                  value={rebuildForm.user_id}
                  onChange={(event) =>
                    setRebuildForm({ ...rebuildForm, user_id: event.target.value })
                  }
                />
              </FormField>
              <FormField
                label="会话 ID（可选）"
                htmlFor="rb-session"
                hint="留空重建该用户所有会话；填写则仅重建该会话。"
              >
                <Input
                  id="rb-session"
                  value={rebuildForm.session_id}
                  onChange={(event) =>
                    setRebuildForm({ ...rebuildForm, session_id: event.target.value })
                  }
                />
              </FormField>
              <FormField
                label="重建 L2 摘要"
                htmlFor="rb-l2"
                hint="L2 是记忆的浓缩摘要；开启会重新生成。"
              >
                <Select
                  value={rebuildForm.rebuild_l2 ? "yes" : "no"}
                  onValueChange={(value) =>
                    setRebuildForm({ ...rebuildForm, rebuild_l2: value === "yes" })
                  }
                >
                  <SelectTrigger id="rb-l2">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="yes">{t("是")}</SelectItem>
                    <SelectItem value="no">{t("否")}</SelectItem>
                  </SelectContent>
                </Select>
              </FormField>
              <FormField
                label="重建 L3 索引"
                htmlFor="rb-l3"
                hint="L3 是长期向量索引；开启会重新嵌入并入库。"
              >
                <Select
                  value={rebuildForm.rebuild_l3 ? "yes" : "no"}
                  onValueChange={(value) =>
                    setRebuildForm({ ...rebuildForm, rebuild_l3: value === "yes" })
                  }
                >
                  <SelectTrigger id="rb-l3">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="yes">{t("是")}</SelectItem>
                    <SelectItem value="no">{t("否")}</SelectItem>
                  </SelectContent>
                </Select>
              </FormField>
            </div>
            <FormField label="操作 ID" htmlFor="rb-op" hint="幂等键。同一份表单内容重复提交会复用同一个任务；留空自动生成。">
              <Input
                id="rb-op"
                value={rebuildForm.operation_id}
                onChange={(event) =>
                  setRebuildForm({ ...rebuildForm, operation_id: event.target.value })
                }
              />
            </FormField>
          </CardContent>
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border p-5">
            <p className="text-body text-foreground-muted">
              {t("重建耗时与用户记忆量成正比，结果可在任务监控页跟踪。")}
            </p>
            <Button
              disabled={!rebuildReady || isMobile || running}
              onClick={() =>
                setPending({
                  kind: "rebuild",
                  title: t("重建"),
                  description: t("将对 {{user}}{{session}} 执行重建（L2: {{l2}}，L3: {{l3}}）。", {
                    user: rebuildForm.user_id,
                    session: rebuildForm.session_id
                      ? t(" 会话 {{session}}", { session: rebuildForm.session_id })
                      : "",
                    l2: rebuildForm.rebuild_l2 ? t("是") : t("否"),
                    l3: rebuildForm.rebuild_l3 ? t("是") : t("否"),
                  }),
                  run: () =>
                    api.rebuildMemory({
                      request_id: request_id(),
                      user_id: rebuildForm.user_id.trim(),
                      session_id: rebuildForm.session_id.trim() || undefined,
                      rebuild_l2: rebuildForm.rebuild_l2,
                      rebuild_l3: rebuildForm.rebuild_l3,
                      operation_id: takeOperationKey(
                        "rebuild",
                        rebuildForm.operation_id,
                        operationFingerprint([
                          rebuildForm.user_id.trim(),
                          rebuildForm.session_id.trim(),
                          rebuildForm.rebuild_l2,
                          rebuildForm.rebuild_l3,
                        ]),
                      ),
                    }),
                })
              }
            >
              {running ? (
                <Skeleton aria-hidden="true" className="size-4 rounded-sm" />
              ) : null}
              {t("执行重建")}
            </Button>
          </div>
        </Card>
      ) : null}

      <AlertDialog
        open={pending !== null}
        onOpenChange={(open) => {
          // running 时不允许 Esc / 点背景关掉对话框：请求还在飞，关掉后用户看不到
          // 结果，也找不到「取消」以外的任何反馈。
          if (open) return;
          if (running) return;
          setPending(null);
          setConfirmText("");
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {t("确认执行：{{title}}", { title: pending?.title ?? "" })}
            </AlertDialogTitle>
            <AlertDialogDescription>{pending?.description}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t("取消")}</AlertDialogCancel>
            <AlertDialogAction
              variant={pending?.kind === "delete" ? "destructive" : "default"}
              onClick={() => pending && void runOp(pending)}
            >
              {t("确认执行")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <p className="text-sm text-foreground-muted">
        {t("提交后可在")}{" "}
        <AppLink
          to="/tasks"
          search={{ tab: "all" }}
          // inline-flex + min-h-11：旧实现是纯内联链接（实测 56×16），
          // 远低于 44px 触达指引。
          className="inline-flex min-h-11 items-center font-medium text-foreground-intense underline underline-offset-4"
        >
          {t("任务监控")}
        </AppLink>{" "}
        {t("跟踪执行状态。")}
      </p>
    </div>
  );
}
