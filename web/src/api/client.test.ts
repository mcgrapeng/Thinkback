/** 请求取消（B2）回归。
 *
 * 旧实现的 `request()` 不接 AbortSignal，快速连打筛选框会同时在飞多个请求
 * （实测：连改 3 次输入，0 个请求被 abort）。慢响应下旧请求的结果可能晚于
 * 新请求落地，把列表覆盖成过期的筛选结果。
 *
 * 修法：queryFn 把 React Query 传入的 signal 透给 fetch，queryKey 变化时
 * React Query 自动 abort 上一次请求。
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { api } from "./client";

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "content-type": "application/json" },
  });
}

/** 记录 fetch 的入参形状，供断言 init 使用。 */
type FetchCall = [url: string, init?: RequestInit];

function lastInit(fetchMock: ReturnType<typeof vi.fn>): RequestInit | undefined {
  const calls = fetchMock.mock.calls as FetchCall[];
  return calls[calls.length - 1]?.[1];
}

function allInits(fetchMock: ReturnType<typeof vi.fn>): RequestInit[] {
  return (fetchMock.mock.calls as FetchCall[]).map((c) => (c[1] ?? {}) as RequestInit);
}

/** 合法的最小响应体（守卫会检查形状）。 */
const OK_MEMORIES = { items: [], total: 0, limit: 50, offset: 0 };
const OK_OVERVIEW = {
  memories: {},
  tasks: {},
  by_classification: {},
  by_source_type: {},
  l3: {
    write_mode: "async",
    executor_workers: 1,
    max_pending_tasks: 10,
    pending_write_tasks: 0,
    cleanup_tasks: 0,
    available_capacity: 10,
  },
  throughput_5min: {
    append_ok: { count: 0, per_minute: 0 },
    append_fail: { count: 0, per_minute: 0 },
    recall_ok: { count: 0, per_minute: 0 },
    recall_fail: { count: 0, per_minute: 0 },
  },
  recent_failed_tasks: [],
  recent_audit_actions: [],
};
const OK_HEALTH = {
  uptime_seconds: 1,
  process_started_at: null,
  app: { name: "t", version: "1", environment: "p", log_level: "i" },
  alembic_current: null,
  db_pool: { size: 1, checked_out: 0, overflow: 0, max_overflow: null },
  grpc: { enabled: false, host: "h", port: 1, max_workers: 1 },
  flags: {
    memory_l2_llm_enabled: false,
    memory_decay_enabled: false,
    memory_infer_facts: false,
    memory_p0_slots: [],
  },
};
const OK_CONFIG = { environment: "prod", fields: [] };

describe("api 透传 AbortSignal（B2）", () => {
  // 旧实现不接 AbortSignal，快速连打筛选框会同时在飞多个请求，慢响应下旧结果可能
  // 晚于新结果落地把列表覆盖成过期筛选结果。
  //
  // 现在 fetch 收到的是**合成** signal（调用方的 + 超时的），所以断言从「同一对象」
  // 改成「语义等价」：调用方 abort 后，fetch 拿到的 signal 必须是 aborted，且 abort
  // 原因不是超时。

  it("GET 路径把 signal 传给 fetch（调用方 abort 后 fetch 的 signal 同步 aborted）", async () => {
    const fetchMock = vi.fn(async () => jsonResponse(OK_MEMORIES));
    vi.stubGlobal("fetch", fetchMock);

    const controller = new AbortController();
    const pending = api.memories({ limit: 50, offset: 0 }, controller.signal);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const init = lastInit(fetchMock);
    expect(init?.signal).toBeInstanceOf(AbortSignal);
    expect(init?.signal?.aborted).toBe(false);

    controller.abort();
    expect(init?.signal?.aborted).toBe(true);
    await pending;
  });

  it("不带 signal 时仍传合成 signal（超时兜底），且初始未 abort", async () => {
    const fetchMock = vi.fn(async () => jsonResponse(OK_MEMORIES));
    vi.stubGlobal("fetch", fetchMock);

    await api.memories({ limit: 50, offset: 0 });

    const init = lastInit(fetchMock);
    expect(init?.signal).toBeInstanceOf(AbortSignal);
    expect(init?.signal?.aborted).toBe(false);
  });

  it("POST 路径也透传 signal", async () => {
    const fetchMock = vi.fn(async () => jsonResponse({ task_id: "t1" }));
    vi.stubGlobal("fetch", fetchMock);

    const controller = new AbortController();
    const pending = api.deleteMemory({ user_id: "u" }, controller.signal);

    const init = lastInit(fetchMock);
    expect(init?.signal?.aborted).toBe(false);
    controller.abort();
    expect(init?.signal?.aborted).toBe(true);
    await pending;
  });

  it("已 abort 的 signal 让 fetch 抛错（取消语义生效）", async () => {
    const controller = new AbortController();
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.signal?.aborted) throw new DOMException("Aborted", "AbortError");
      return jsonResponse(OK_MEMORIES);
    });
    vi.stubGlobal("fetch", fetchMock);

    controller.abort();
    await expect(
      api.memories({ limit: 50, offset: 0 }, controller.signal),
    ).rejects.toThrow();
  });

  it("所有 GET 入口都接受 signal 参数并透传", async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (url.includes("/overview")) return jsonResponse(OK_OVERVIEW);
      if (url.includes("/health/detail")) return jsonResponse(OK_HEALTH);
      if (url.includes("/tasks")) return jsonResponse([]);
      if (url.includes("/source")) return jsonResponse({ memory: {}, rounds: [] });
      if (url.includes("/audit")) return jsonResponse([]);
      if (url.includes("/config")) return jsonResponse(OK_CONFIG);
      return jsonResponse([]);
    });
    vi.stubGlobal("fetch", fetchMock);
    const controller = new AbortController();

    await api.overview(controller.signal);
    await api.healthDetail(controller.signal);
    await api.tasks({ limit: 50 }, controller.signal);
    await api.memorySource("m1", controller.signal);
    await api.audit({ limit: 50 }, controller.signal);
    await api.config(controller.signal);

    const inits = allInits(fetchMock);
    expect(inits).toHaveLength(6);
    for (const init of inits) {
      expect(init.signal, "每个 GET 都要带 signal").toBeInstanceOf(AbortSignal);
      expect(init.signal?.aborted).toBe(false);
    }
  });

  it("请求完成后调用方再 abort 不影响已结束的请求（监听已清理，不泄漏）", () => {
    // withTimeout 在请求结束时移除 abort 监听。如果不清理，每个在飞请求都会在
    // 调用方的 signal 上挂一个永久监听（连打筛选框 = 累积监听器）。
    const fetchMock = vi.fn(async () => jsonResponse(OK_MEMORIES));
    vi.stubGlobal("fetch", fetchMock);
    const controller = new AbortController();

    return api.memories({ limit: 50, offset: 0 }, controller.signal).then(() => {
      const init = lastInit(fetchMock);
      controller.abort();
      // 请求已结束：合成 signal 不再跟随（监听已移除）
      expect(init?.signal?.aborted).toBe(false);
    });
  });

  it("所有 POST 入口都接受 signal 参数并透传", async () => {
    const fetchMock = vi.fn(async () => jsonResponse({ task_id: "t1" }));
    vi.stubGlobal("fetch", fetchMock);
    const controller = new AbortController();

    await api.deleteMemory({ user_id: "u" }, controller.signal);
    await api.updateMemory({ user_id: "u" }, controller.signal);
    await api.rebuildMemory({ user_id: "u" }, controller.signal);

    const inits = allInits(fetchMock);
    expect(inits).toHaveLength(3);
    for (const init of inits) {
      expect(init.signal).toBeInstanceOf(AbortSignal);
    }
  });
});
