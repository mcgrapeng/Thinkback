/** P4 治理操作台:Editorial Premium 重做。
 *
 * 3 个操作(删除/更新/重建)各一张 elevated 卡,字段 label 在上、控件在下。
 * 删除要求复述 user_id(sc=all);所有操作经 AlertDialog 二次确认。
 * 操作中按钮 disabled + 骨架占位,toast 含\"查看任务\"跳转。
 */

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

  const request_id = () => `admin-${Date.now()}`;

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
    setRunning(true);
    try {
      const result = (await op.run()) as { task_id?: string };
      const taskId = result?.task_id;
      // 提交成功后让任务 / 总览缓存失效：旧实现不 invalidate，toast 的「查看任务」
      // 跳过去看不到刚提交的任务（实测：提交后 refetch 0 次，列表里没有新 task）。
      void queryClient.invalidateQueries({ queryKey: ["admin", "tasks"] });
      void queryClient.invalidateQueries({ queryKey: ["admin", "overview"] });
      void queryClient.invalidateQueries({ queryKey: ["admin", "audit"] });
      toast.success(`${op.title} 已提交`, {
        description: taskId ? `任务 ${taskId} · 后台执行中` : "已进入后台任务队列",
        action: taskId
          ? { label: "查看任务", onClick: () => navigate({ to: "/tasks", search: { tab: "all" } }) }
          : undefined,
        duration: 6000,
      });
    } catch (error) {
      toast.error(`${op.title} 失败`, {
        description: errorDetail(error),
        duration: 8000,
      });
    } finally {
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

      {isMobile ? (
        <div className="flex items-start gap-3 rounded-2xl border border-warning-strong/30 bg-warning-soft p-4 animate-editorial-fade-up">
          <ShieldAlert aria-hidden="true" className="mt-0.5 size-5 shrink-0 text-warning" />
          <div>
            <p className="text-sm font-medium text-foreground-intense">移动端仅可查看</p>
            <p className="mt-0.5 text-body text-foreground-muted">治理操作请在桌面端执行</p>
          </div>
        </div>
      ) : null}

      {/* 操作选择：role="group" + aria-pressed，不是 tablist。
          三个表单是并列的危险操作，不是「同一内容的不同视图」；tab 语义会暗示
          tabpanel（实测无 aria-controls / 无 tabpanel / 方向键不动）。 */}
      <div
        className="flex flex-wrap items-center gap-2 sm:gap-3"
        role="group"
        aria-label="治理操作类型"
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
              删除记忆
            </CardTitle>
            <CardDescription>
              按范围删除指定用户的记忆并留下删除屏障;用户全局删除不可逆。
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
                hint="单条=精准删除一条记忆;会话=删一个 session 的所有记忆;用户全局=删该用户所有记忆且不可逆。"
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
                    <SelectItem value="memory">单条记忆</SelectItem>
                    <SelectItem value="session">整个会话</SelectItem>
                    <SelectItem value="all">用户全局（不可逆）</SelectItem>
                  </SelectContent>
                </Select>
              </FormField>
            </div>

            {deleteForm.scope === "memory" ? (
              <FormField
                label="记忆 ID"
                htmlFor="del-memory"
                hint="从记忆浏览器可复制;模糊匹配将精确到单条。"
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
                      hint={`输入 ${deleteForm.user_id || "用户 ID"} 后按钮才会启用。`}
                      error={mismatch ? "与上方用户 ID 不一致，请重新输入。" : undefined}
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
                  用户全局删除将抹除该用户全部记忆,且审计记录中标记为不可恢复。
                </p>
              </div>
            ) : null}
            <FormField
              label="操作 ID"
              htmlFor="del-op"
              hint="幂等键。同一份表单内容重复提交会复用同一个任务不会重复执行;改内容才换新键。留空自动生成。"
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
              执行后进入后台任务队列,结果可在任务监控页跟踪。
            </p>
            <Button
              variant="destructive"
              disabled={!deleteReady || isMobile || running}
              onClick={() =>
                setPending({
                  kind: "delete",
                  title: "删除",
                  description: deleteIsAll
                    ? `将删除 ${deleteForm.user_id} 的全部记忆并留下删除屏障,操作不可逆。`
                    : `将对 ${deleteForm.user_id} 执行 ${deleteForm.scope === "memory" ? "单条" : "会话"}删除。`,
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
              {running && pending?.kind === "delete" ? (
                <Skeleton aria-hidden="true" className="size-4 rounded-sm" />
              ) : null}
              执行删除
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
              更新记忆正文
            </CardTitle>
            <CardDescription>覆写指定记忆的文本内容,原内容进入审计留痕。</CardDescription>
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
              hint="将完整替换原内容;原内容会进审计可恢复。"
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
              hint="幂等键。同一份表单内容重复提交会复用同一个任务;留空自动生成。"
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
              执行后进入后台任务队列,结果可在任务监控页跟踪。
            </p>
            <Button
              disabled={!updateReady || isMobile || running}
              onClick={() =>
                setPending({
                  kind: "update",
                  title: "更新",
                  description: `将更新记忆 ${updateForm.memory_id} 的正文。`,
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
              {running && pending?.kind === "update" ? (
                <Skeleton aria-hidden="true" className="size-4 rounded-sm" />
              ) : null}
              执行更新
            </Button>
          </div>
        </Card>
      ) : null}

      {/* ── 重建 ─────────────────────────────────────────── */}
      {activeTab === "rebuild" ? (
        <Card variant="elevated" className="max-w-2xl animate-editorial-fade-up border-l-[3px] border-l-neutral-strong">
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base">
              <RefreshCw aria-hidden="true" className="size-4 text-neutral" />
              重建记忆索引
            </CardTitle>
            <CardDescription>从 journal 原文重放,重建 L2 摘要与 L3 长期索引。</CardDescription>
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
                hint="留空重建该用户所有会话;填写则仅重建该会话。"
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
                hint="L2 是记忆的浓缩摘要;开启会重新生成。"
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
                    <SelectItem value="yes">是</SelectItem>
                    <SelectItem value="no">否</SelectItem>
                  </SelectContent>
                </Select>
              </FormField>
              <FormField
                label="重建 L3 索引"
                htmlFor="rb-l3"
                hint="L3 是长期向量索引;开启会重新嵌入并入库。"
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
                    <SelectItem value="yes">是</SelectItem>
                    <SelectItem value="no">否</SelectItem>
                  </SelectContent>
                </Select>
              </FormField>
            </div>
            <FormField label="操作 ID" htmlFor="rb-op" hint="幂等键。同一份表单内容重复提交会复用同一个任务;留空自动生成。">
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
              重建耗时与用户记忆量成正比,结果可在任务监控页跟踪。
            </p>
            <Button
              disabled={!rebuildReady || isMobile || running}
              onClick={() =>
                setPending({
                  kind: "rebuild",
                  title: "重建",
                  description: `将对 ${rebuildForm.user_id}${
                    rebuildForm.session_id ? ` 会话 ${rebuildForm.session_id}` : ""
                  } 执行重建（L2: ${rebuildForm.rebuild_l2 ? "是" : "否"}，L3: ${
                    rebuildForm.rebuild_l3 ? "是" : "否"
                  }）。`,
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
              {running && pending?.kind === "rebuild" ? (
                <Skeleton aria-hidden="true" className="size-4 rounded-sm" />
              ) : null}
              执行重建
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
            <AlertDialogTitle>确认执行:{pending?.title}</AlertDialogTitle>
            <AlertDialogDescription>{pending?.description}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction
              variant={pending?.kind === "delete" ? "destructive" : "default"}
              onClick={() => pending && void runOp(pending)}
            >
              确认执行
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <p className="text-sm text-foreground-muted">
        提交后可在{" "}
        <AppLink
          to="/tasks"
          search={{ tab: "all" }}
          className="font-medium text-foreground-intense underline underline-offset-4"
        >
          任务监控
        </AppLink>{" "}
        跟踪执行状态。
      </p>
    </div>
  );
}
