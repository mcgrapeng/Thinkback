/** 滚动恢复缓存 key 的粒度。
 *
 * 两个实测出来的坑：
 *
 * 1. 默认 key 是 `location.href`（含全部 search）。但记忆/任务/治理页把筛选同步进
 *    URL 且用 `replace: true` —— 后退回到的 entry 已被 replace 覆盖，href 与离开时
 *    不同，缓存对不上（实测：只开 scrollRestoration 时后退恢复仍是 0）。
 *
 * 2. 只用 pathname 也不行：`/memories?page=1` 与 `?page=2` 会共用一个缓存槽。
 *    在第 2 页滚到某处后离开、后退回来，会恢复到第 1 页的滚动位置 —— 跨页串槽。
 *
 * 所以粒度取「pathname + page」：page 是唯一「换了内容」的 search 维度
 * （筛选文本变化只是同一批数据的不同切片，不换页）。
 */

/** 判定某个 search 值是否应参与滚动 key。 */
export function scrollKeyFor(pathname: string, search: Record<string, unknown> | undefined): string {
  const page = search?.page;
  // page 缺省或为 1 时不拼后缀：/memories 与 /memories?page=1 是同一页内容
  if (page === undefined || page === null || page === "1" || page === 1) return pathname;
  return `${pathname}?page=${String(page)}`;
}
