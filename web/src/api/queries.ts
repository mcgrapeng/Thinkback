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
    refetchInterval: 30_000,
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
    refetchInterval: 30_000,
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
    refetchInterval: 30_000,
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
