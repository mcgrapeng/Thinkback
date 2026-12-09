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

describe("api 透传 AbortSignal（B2）", () => {
  it("GET 路径把 signal 传给 fetch", async () => {
    const fetchMock = vi.fn(async () => jsonResponse({ items: [], total: 0, limit: 50, offset: 0 }));
    vi.stubGlobal("fetch", fetchMock);

    const controller = new AbortController();
    await api.memories({ limit: 50, offset: 0 }, controller.signal);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(lastInit(fetchMock)?.signal).toBe(controller.signal);
  });

  it("不带 signal 时不传 undefined 键（避免污染 init）", async () => {
    const fetchMock = vi.fn(async () => jsonResponse({ items: [], total: 0, limit: 50, offset: 0 }));
    vi.stubGlobal("fetch", fetchMock);

    await api.memories({ limit: 50, offset: 0 });

    const init = lastInit(fetchMock);
    expect(init && "signal" in init).toBe(false);
  });

  it("POST 路径也透传 signal", async () => {
    const fetchMock = vi.fn(async () => jsonResponse({ task_id: "t1" }));
    vi.stubGlobal("fetch", fetchMock);

    const controller = new AbortController();
    await api.deleteMemory({ user_id: "u" }, controller.signal);

    expect(lastInit(fetchMock)?.signal).toBe(controller.signal);
  });

  it("已 abort 的 signal 让 fetch 抛错（取消语义生效）", async () => {
    const controller = new AbortController();
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.signal?.aborted) throw new DOMException("Aborted", "AbortError");
      return jsonResponse({ items: [], total: 0, limit: 50, offset: 0 });
    });
    vi.stubGlobal("fetch", fetchMock);

    controller.abort();
    await expect(
      api.memories({ limit: 50, offset: 0 }, controller.signal),
    ).rejects.toThrow();
  });

  it("所有 GET 入口都接受 signal 参数", async () => {
    const fetchMock = vi.fn(async () => jsonResponse([]));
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
      expect(init.signal).toBe(controller.signal);
    }
  });

  it("所有 POST 入口都接受 signal 参数", async () => {
    const fetchMock = vi.fn(async () => jsonResponse({ task_id: "t1" }));
    vi.stubGlobal("fetch", fetchMock);
    const controller = new AbortController();

    await api.deleteMemory({ user_id: "u" }, controller.signal);
    await api.updateMemory({ user_id: "u" }, controller.signal);
    await api.rebuildMemory({ user_id: "u" }, controller.signal);

    const inits = allInits(fetchMock);
    expect(inits).toHaveLength(3);
    for (const init of inits) {
      expect(init.signal).toBe(controller.signal);
    }
  });
});
