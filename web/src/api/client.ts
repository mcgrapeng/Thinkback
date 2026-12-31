/** /admin/api 统一客户端：错误规整。内网直连，不带鉴权头。 */

import {
  ApiShapeError,
  expectArray,
  expectKeys,
  expectNested,
  expectNestedArray,
  expectObject,
} from "./guards";
import i18n from "@/lib/i18n";

export { ApiShapeError };

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/** 请求超时（毫秒）。旧实现没有任何超时：后端挂起 20s，页面骨架 + 进度条一直跑，
 *  用户拿不到任何解释。加了上限后超时会抛 ApiError(408)，页面错误态可重试。 */
export const REQUEST_TIMEOUT_MS = 15_000;

/* ── 离线缓存标记 ──────────────────────────────────────────────
 * Service Worker 断网时会用缓存里的旧响应顶上，并加
 * `X-Thinkback-Offline-Cache: 1`。页面必须能说清楚「这是缓存数据」——
 * 否则用户会以为看到的是实时状态（比如「有效记忆 1,203」其实是半小时前的）。
 *
 * 标志放在模块级（而不是 context）：所有 API 请求都经过这里，
 * 而 OfflineBanner 在 Layout 顶层，需要跨组件读取。
 */
let servingFromCache = false;
const cacheListeners = new Set<(value: boolean) => void>();

export function setServingFromCache(value: boolean): void {
  if (servingFromCache === value) return;
  servingFromCache = value;
  for (const listener of cacheListeners) listener(value);
}

/** 当前是否有请求正在返回离线缓存数据。 */
export function isServingFromCache(): boolean {
  return servingFromCache;
}

/** 订阅离线缓存状态变化（返回取消订阅函数）。 */
export function subscribeServingFromCache(listener: (value: boolean) => void): () => void {
  cacheListeners.add(listener);
  return () => cacheListeners.delete(listener);
}

/** 超时错误：与 HTTP 错误同构，便于页面统一处理。 */
export class ApiTimeoutError extends ApiError {
  constructor(path: string) {
    super(408, i18n.t("请求超时（{{seconds}}s）:{{path}}", { seconds: REQUEST_TIMEOUT_MS / 1000, path }));
    this.name = "ApiTimeoutError";
  }
}

/** 把调用方的 signal 与超时 signal 合成一个；超时优先报 ApiTimeoutError。 */
function withTimeout(signal?: AbortSignal): { signal: AbortSignal; timedOut: () => boolean } {
  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, REQUEST_TIMEOUT_MS);
  const forward = () => controller.abort();
  // 已 abort 的 signal 不会再触发 abort 事件（addEventListener 对已触发的事件不补发），
  // 必须手动把状态传下去，否则「queryKey 变化后 React Query 取消上一次请求」在
  // 竞态下会失效。
  if (signal?.aborted) controller.abort();
  else signal?.addEventListener("abort", forward);
  const done = () => {
    clearTimeout(timer);
    signal?.removeEventListener("abort", forward);
  };
  return {
    signal: controller.signal,
    timedOut: () => {
      const hit = timedOut;
      done();
      return hit;
    },
  };
}

async function request<T>(path: string, init?: RequestInit, signal?: AbortSignal): Promise<T> {
  const { signal: composed, timedOut } = withTimeout(signal);
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      headers: {
        ...init?.headers,
      },
      signal: composed,
    });
  } catch (error) {
    // 调用方主动 abort（queryKey 变化）不该被当成超时
    if (signal?.aborted) throw error;
    if (timedOut()) throw new ApiTimeoutError(path);
    throw error;
  }
  timedOut();
  // Service Worker 在断网时会用缓存里的旧响应顶上，并打上这个 header。
  // 标记出来是为了让页面能说清楚「这是缓存数据」而不是假装是实时的。
  setServingFromCache(response.headers.get("X-Thinkback-Offline-Cache") === "1");
  if (!response.ok) {
    const detail = await response.text().catch(() => "");
    throw new ApiError(response.status, detail || response.statusText);
  }
  return (await response.json()) as T;
}

export interface L3BackgroundStatus {
  write_mode: string;
  executor_workers: number;
  max_pending_tasks: number;
  pending_write_tasks: number;
  cleanup_tasks: number;
  available_capacity: number;
}

export interface OverviewResponse {
  memories: Record<string, number>;
  tasks: Record<string, number>;
  by_classification: Record<string, number>;
  by_source_type: Record<string, number>;
  /** 可选：真实后端 overview_stats() 不产出趋势，只有 mock 有。缺失时趋势区降级为空。 */
  trends?: {
    active_memories_24h: number[];
    running_tasks_24h: number[];
    failed_24h: number[];
    l3_queue_24h: number[];
    recall_24h: number[];
  };
  l3: L3BackgroundStatus;
  throughput_5min: {
    /** 可选：真实 metrics.snapshot() 只返回 {count, per_minute}，不含 timeline。 */
    append_ok: { count: number; per_minute: number; timeline?: number[] };
    append_fail: { count: number; per_minute: number; timeline?: number[] };
    recall_ok: { count: number; per_minute: number; timeline?: number[] };
    recall_fail: { count: number; per_minute: number; timeline?: number[] };
  };
  recent_failed_tasks: Array<{
    task_id: string;
    request_id: string;
    op_type: string;
    status: string;
    scope: Record<string, unknown>;
    last_error: string;
    retry_count: number;
  }>;
  recent_audit_actions: Array<{
    audit_id: string;
    created_at: string | null;
    operator: string;
    action: string;
    target: string;
  }>;
}

export interface ReclaimResponse {
  reclaimed_count: number;
  reclaimed_task_ids: string[];
}

export interface HealthDetailResponse {
  uptime_seconds: number;
  process_started_at: number | null;
  app: { name: string; version: string; environment: string; log_level: string };
  alembic_current: string | null;
  db_pool: {
    size: number;
    checked_out: number;
    overflow: number;
    max_overflow: number | null;
  };
  grpc: {
    enabled: boolean;
    host: string;
    port: number;
    max_workers: number;
  };
  flags: {
    memory_l2_llm_enabled: boolean;
    memory_decay_enabled: boolean;
    memory_infer_facts: boolean;
    memory_p0_slots: string[];
  };
}

export interface TaskItem {
  task_id: string;
  request_id: string;
  op_type: string;
  status: string;
  scope: Record<string, unknown>;
  last_error: string | null;
  result: Record<string, unknown> | null;
  retry_count?: number;
}

export interface AdminMemoryItem {
  memory_id: string;
  backend_memory_id: string;
  user_id: string;
  memory_scope_id: string;
  memory_text: string;
  memory_status: string;
  memory_type: string | null;
  data_classification: string;
  source_refs: Array<{ session_id?: string; round_id?: string }>;
  valid_at: string | null;
  invalid_at: string | null;
  /** TTL 到期时刻（None = 永不过期）。
   *
   * 旧实现前端类型里没这个字段，所以后端明明返回了（schemas.py 的
   * AdminMemoryItem.expires_at）却从不展示 —— 治理人员看不到一条记忆
   * 什么时候会过期，也看不出「已过期但状态仍是 ACTIVE」的情况
   * （后端有意保留过期条目以便查看与擦除，状态不会自动变 DELETED）。 */
  expires_at: string | null;
  last_recalled_at: string | null;
  recall_count: number;
  conflict_slot: string | null;
}

export interface MemoryListResponse {
  items: AdminMemoryItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface MemorySourceResponse {
  memory: AdminMemoryItem;
  rounds: Array<{
    round_id: string;
    session_id: string | null;
    source_timestamp: string | null;
    messages: Array<{ message_id?: string; role?: string; content?: string; timestamp?: string }>;
  }>;
}

/** 实体边（B7(a) / ADR-0042）：一条事实讲哪个实体。 */
export interface EntityEdge {
  edge_id: string;
  memory_id: string;
  entity_name: string;
  entity_kind: string;
  memory_text: string;
  memory_status: string;
  memory_type: string | null;
}

export interface EntityEdgeListResponse {
  edges: EntityEdge[];
  total: number;
}

export interface AuditItem {
  audit_id: string;
  created_at: string;
  operator: string;
  action: string;
  target: string;
  detail: Record<string, unknown>;
}

export interface ConfigResponse {
  environment: string;
  fields: Array<{ name: string; value: unknown }>;
}

async function post<T>(
  path: string,
  body: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const { signal: composed, timedOut } = withTimeout(signal);
  let response: Response;
  try {
    response = await fetch(path, {
      method: "POST",
      headers: {
        "content-type": "application/json",
      },
      body: JSON.stringify(body),
      signal: composed,
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    if (timedOut()) throw new ApiTimeoutError(path);
    throw error;
  }
  timedOut();
  if (!response.ok) {
    const detail = await response.text().catch(() => "");
    throw new ApiError(response.status, detail || response.statusText);
  }
  return (await response.json()) as T;
}

function queryOf(params: Record<string, string | number | undefined>): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") query.set(key, String(value));
  }
  const suffix = query.toString();
  return suffix ? `?${suffix}` : "";
}

// ── 响应形状守卫 ──────────────────────────────────────────────────
// 实测：7 种缺字段响应全部在渲染期抛 TypeError 并吃掉整个外壳。守卫放在 queryFn
// 这一层，形状不对就进 error 态，页面自己的 EmptyState（带重试）接住。
// trends / timeline 是可选的（真实后端不返回），不算缺失。

function guardOverview(raw: unknown): OverviewResponse {
  const data = expectObject(raw, "overview");
  for (const key of ["memories", "tasks", "by_classification", "by_source_type", "l3", "throughput_5min"]) {
    expectNested(data, key, "overview");
  }
  const throughput = expectNested(data, "throughput_5min", "overview");
  for (const key of ["append_ok", "append_fail", "recall_ok", "recall_fail"]) {
    expectNested(throughput, key, "overview.throughput_5min");
  }
  expectNestedArray(data, "recent_failed_tasks", "overview");
  expectNestedArray(data, "recent_audit_actions", "overview");
  return data as unknown as OverviewResponse;
}

function guardHealthDetail(raw: unknown): HealthDetailResponse {
  const data = expectObject(raw, "health/detail");
  for (const key of ["app", "db_pool", "grpc", "flags"]) {
    expectNested(data, key, "health/detail");
  }
  const flags = expectNested(data, "flags", "health/detail");
  if (!Array.isArray(flags.memory_p0_slots)) {
    throw new ApiShapeError(i18n.t("health/detail.flags.memory_p0_slots 应为数组"));
  }
  return data as unknown as HealthDetailResponse;
}

function guardTasks(raw: unknown): TaskItem[] {
  const rows = expectArray(raw, "tasks");
  rows.forEach((row, index) => {
    const item = expectObject(row, `tasks[${index}]`);
    expectKeys(item, ["task_id", "request_id", "op_type", "status", "scope"], `tasks[${index}]`);
  });
  return rows as TaskItem[];
}

function guardMemories(raw: unknown): MemoryListResponse {
  const data = expectObject(raw, "memories");
  expectNestedArray(data, "items", "memories");
  expectKeys(data, ["total", "limit", "offset"], "memories");
  return data as unknown as MemoryListResponse;
}

function guardMemorySource(raw: unknown): MemorySourceResponse {
  const data = expectObject(raw, "memories/{id}/source");
  expectNested(data, "memory", "memories/{id}/source");
  expectNestedArray(data, "rounds", "memories/{id}/source");
  return data as unknown as MemorySourceResponse;
}

function guardEntityEdges(raw: unknown): EntityEdgeListResponse {
  const data = expectObject(raw, "entity-edges");
  expectNestedArray(data, "edges", "entity-edges");
  expectKeys(data, ["total"], "entity-edges");
  return data as unknown as EntityEdgeListResponse;
}

function guardAudit(raw: unknown): AuditItem[] {
  const rows = expectArray(raw, "audit");
  rows.forEach((row, index) => {
    const item = expectObject(row, `audit[${index}]`);
    expectKeys(item, ["audit_id", "created_at", "operator", "action", "target", "detail"], `audit[${index}]`);
  });
  return rows as AuditItem[];
}

function guardConfig(raw: unknown): ConfigResponse {
  const data = expectObject(raw, "config");
  expectNestedArray(data, "fields", "config");
  expectKeys(data, ["environment"], "config");
  return data as unknown as ConfigResponse;
}

export const api = {
  overview: async (signal?: AbortSignal) =>
    guardOverview(await request<unknown>("/admin/api/overview", undefined, signal)),
  healthDetail: async (signal?: AbortSignal) =>
    guardHealthDetail(await request<unknown>("/admin/api/health/detail", undefined, signal)),
  reclaimOrphanTasks: () =>
    post<ReclaimResponse>("/admin/api/maintenance/reclaim-orphan-tasks", {}),
  tasks: async (
    params: { statuses?: string; limit?: number; offset?: number },
    signal?: AbortSignal,
  ) => {
    const query = new URLSearchParams();
    if (params.statuses) query.set("statuses", params.statuses);
    if (params.limit) query.set("limit", String(params.limit));
    if (params.offset !== undefined) query.set("offset", String(params.offset));
    const suffix = query.toString();
    return guardTasks(
      await request<unknown>(`/admin/api/tasks${suffix ? `?${suffix}` : ""}`, undefined, signal),
    );
  },
  memories: async (
    params: {
      user_id?: string;
      memory_scope_id?: string;
      statuses?: string;
      limit?: number;
      offset?: number;
    },
    signal?: AbortSignal,
  ) => guardMemories(await request<unknown>(`/admin/api/memories${queryOf(params)}`, undefined, signal)),
  memorySource: async (memoryId: string, signal?: AbortSignal) =>
    guardMemorySource(
      await request<unknown>(
        `/admin/api/memories/${encodeURIComponent(memoryId)}/source`,
        undefined,
        signal,
      ),
    ),
  entityEdges: async (
    params: { user_id?: string; memory_scope_id?: string; entity_name?: string; limit?: number },
    signal?: AbortSignal,
  ) =>
    guardEntityEdges(
      await request<unknown>(`/admin/api/entity-edges${queryOf(params)}`, undefined, signal),
    ),
  audit: async (params: { action?: string; limit?: number; offset?: number }, signal?: AbortSignal) =>
    guardAudit(await request<unknown>(`/admin/api/audit${queryOf(params)}`, undefined, signal)),
  config: async (signal?: AbortSignal) =>
    guardConfig(await request<unknown>("/admin/api/config", undefined, signal)),
  deleteMemory: (body: Record<string, unknown>, signal?: AbortSignal) =>
    post<Record<string, unknown>>("/admin/api/delete", body, signal),
  updateMemory: (body: Record<string, unknown>, signal?: AbortSignal) =>
    post<Record<string, unknown>>("/admin/api/update", body, signal),
  rebuildMemory: (body: Record<string, unknown>, signal?: AbortSignal) =>
    post<Record<string, unknown>>("/admin/api/rebuild", body, signal),
};
