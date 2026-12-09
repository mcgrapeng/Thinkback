/** 选择集辅助：稳定 ID 选择集 + 行数夹取。
 *
 * 存在理由（都是实测出来的旧实现缺陷）：
 *
 * - 旧实现用**行下标字符串**（`String(i)`）当 key。选中第 1 页 row0/row1 后翻页，
 *   下标原样指向第 2 页的 row0/row1 → 点「对比」比对的是另外两条记忆，且无任何警告。
 *   这里改成存稳定 ID，并在数据变更后剔除已不存在的 ID。
 *
 * - 旧实现把 `totalItems` 硬编码成 50（注释写着「PAGE_SIZE，用于键盘导航范围」）。
 *   只有 3 行数据时点「全选」→ 底部条显示「50 条已选」。
 *   这里提供 `selectionCount` 强制走实际行数。
 */

/**
 * 剔除选择集中已不在当前数据里的 ID。
 *
 * 纯函数：不修改入参。返回的集合只保留 `availableIds` 中存在的项。
 */
export function pruneSelection(
  selected: ReadonlySet<string>,
  availableIds: readonly string[],
): Set<string> {
  const available = new Set(availableIds);
  const next = new Set<string>();
  for (const id of selected) {
    if (available.has(id)) next.add(id);
  }
  return next;
}

/** 可选行数，负数夹到 0（防御 URL 上 page 越界导致的 NaN / -1）。 */
export function selectionCount(itemCount: number): number {
  if (!Number.isFinite(itemCount) || itemCount <= 0) return 0;
  return Math.floor(itemCount);
}
