/** TanStack Query hooks。
 *
 * 约定：
 * - 所有 queryFn 透传 `signal`（B2）。queryKey 变化时 React Query 自动 abort 上一次
 *   请求，旧的筛选结果不会晚于新的落地并覆盖列表。
 * - 列表类查询带 `placeholderData: keepPreviousData`（B7 的一部分）：换页/换筛选时
 *   保留上一页内容直到新数据到达，避免「列表消失 → 骨架 → 列表」的三段跳。
 */

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";

/**
 * 轮询间隔：页面不可见时暂停。
 *
 * 旧实现是写死的 `refetchInterval: 30_000`，不看标签页可见性：
 * 后台标签页仍在每 30s 发一次请求，回到前台就看到数据已经「偷偷」变了。
 * 而且每次轮询都会触发顶部进度条闪烁（实测：overview 每 30s 一次 SHOWN→
 * hidden，约 25ms）—— 用户没做任何操作，注意力却被抢走。
 *
 * 用函数形式：返回 false 即暂停该次轮询（TanStack Query 5 的语义）。
 */
function pollInterval(ms: number): number | false {
  if (typeof document !== "undefined" && document.hidden) return false;
  return ms;
}

export type MemoryFilters = {
  user_id?: string;
  memory_scope_id?: string;
  statuses?: string;
  page: number;
};

export function useOverview() {
  return useQuery({
    queryKey: ["admin", "overview"],
    queryFn: ({ signal }) => api.overview(signal),
    refetchInterval: () => pollInterval(30_000),
    // 30s 轮询里一次失败不该把整个仪表盘换成错误态。旧实现没有 placeholderData：
    // 实测有数据时 abort 一次轮询 → hero 数字消失、4 张 pulse 卡全没、整页变成
    // 「无法加载总览数据」。保留上一次的数据，错误用顶部条幅提示。
    placeholderData: keepPreviousData,
  });
}

export function useHealthDetail() {
  return useQuery({
    queryKey: ["admin", "health-detail"],
    queryFn: ({ signal }) => api.healthDetail(signal),
    refetchInterval: () => pollInterval(30_000),
    placeholderData: keepPreviousData,
  });
}

export function useReclaimOrphanTasks() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: api.reclaimOrphanTasks,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["admin", "overview"] });
      void queryClient.invalidateQueries({ queryKey: ["admin", "tasks"] });
    },
  });
}

export const TASKS_PAGE_SIZE = 50;

export function useTasks(statuses: string | undefined, page = 1) {
  return useQuery({
    queryKey: ["admin", "tasks", statuses ?? "all", page],
    queryFn: ({ signal }) =>
      api.tasks(
        // 多要 1 行用于判定 hasMore（后端只回裸数组，没有 total）。见 tasks.tsx。
        {
          statuses,
          limit: TASKS_PAGE_SIZE + 1,
          offset: (page - 1) * TASKS_PAGE_SIZE,
        },
        signal,
      ),
    refetchInterval: () => pollInterval(30_000),
    placeholderData: keepPreviousData,
  });
}

export const PAGE_SIZE = 50;

export function useMemories(filters: MemoryFilters) {
  return useQuery({
    queryKey: ["admin", "memories", filters],
    queryFn: ({ signal }) =>
      api.memories(
        {
          user_id: filters.user_id || undefined,
          memory_scope_id: filters.memory_scope_id || undefined,
          statuses: filters.statuses || undefined,
          limit: PAGE_SIZE,
          offset: (filters.page - 1) * PAGE_SIZE,
        },
        signal,
      ),
    // 记忆列表也轮询：治理台改了记忆，浏览器列表要能看到变化。
    // 旧实现没有 refetchInterval，页面也没有刷新按钮、没有新鲜度指示 ——
    // 用户看着一份可能已经过期的列表而毫无察觉（实测：提交删除后
    // /admin/api/memories 请求计数不变，staleTime 15s 内回去拿到旧数据）。
    refetchInterval: () => pollInterval(30_000),
    placeholderData: keepPreviousData,
  });
}

/** 图谱页取样上限：后端 `/admin/api/memories` 的 limit 上限是 200。
 *
 * 图谱不是全量视图 —— 一次画全库会变成一团糊。200 条是接口能一次给到的
 * 最大页，页面自己把「这是取样」写出来（不许让人以为是全量）。 */
export const GRAPH_SAMPLE_SIZE = 200;

export function useEntityEdges(limit = 200) {
  return useQuery({
    queryKey: ["admin", "entity-edges", limit],
    queryFn: ({ signal }) => api.entityEdges({ limit }, signal),
    refetchInterval: () => pollInterval(30_000),
    placeholderData: keepPreviousData,
  });
}

export function useMemoryGraph() {
  return useQuery({
    queryKey: ["admin", "memories", "graph"],
    queryFn: ({ signal }) => api.memories({ limit: GRAPH_SAMPLE_SIZE, offset: 0 }, signal),
    refetchInterval: () => pollInterval(30_000),
    placeholderData: keepPreviousData,
  });
}

export function useMemorySource(memoryId: string | null) {
  return useQuery({
    queryKey: ["admin", "memory-source", memoryId],
    queryFn: ({ signal }) => api.memorySource(memoryId as string, signal),
    enabled: memoryId !== null,
  });
}

export function useAudit(params: { action?: string; limit?: number }) {
  return useQuery({
    queryKey: ["admin", "audit", params.action ?? "all", params.limit ?? 100],
    queryFn: ({ signal }) =>
      api.audit({ action: params.action || undefined, limit: params.limit }, signal),
    placeholderData: keepPreviousData,
  });
}

export function useConfig() {
  return useQuery({
    queryKey: ["admin", "config"],
    queryFn: ({ signal }) => api.config(signal),
    staleTime: 300_000,
  });
}
