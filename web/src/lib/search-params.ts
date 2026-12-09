/** URL search 参数校验：把不可信字符串收敛成合法值。
 *
 * 旧实现 6 个路由全无 `validateSearch`，`useSearch` 的返回值被 `as { ... }` 硬断言，
 * 于是：
 *   - `?page=0` → 发出 `offset=-50`（后端 422，被 React Query 吞掉重试）
 *   - `?status=BOGUS` → 发出 `statuses=BOGUS`（后端 400）
 *   - 任意长字符串进查询串与 UI
 *
 * 这些函数**永不抛错**：深链是外部输入，坏值一律回落默认。
 */

/** 页码上限：offset = (page-1) * 50，10000 页 = 50 万行，够用且不溢出。 */
const MAX_PAGE = 10_000;

/** 单个字符串参数的最大长度。 */
const MAX_STRING_LENGTH = 128;

/** 正整数页码，非法/越界一律回落 1（保证 offset 不为负）。 */
export function parsePage(raw: unknown): number {
  if (typeof raw === "number") {
    if (!Number.isFinite(raw)) return 1;
    const floored = Math.floor(raw);
    if (floored < 1) return 1;
    return Math.min(floored, MAX_PAGE);
  }
  if (typeof raw !== "string") return 1;
  const trimmed = raw.trim();
  if (!/^\d+$/.test(trimmed)) return 1;
  const parsed = Number.parseInt(trimmed, 10);
  if (!Number.isFinite(parsed) || parsed < 1) return 1;
  return Math.min(parsed, MAX_PAGE);
}

/** 白名单枚举值，非法回落默认。大小写敏感：不猜调用方意图。 */
export function parseStatus<T extends string>(
  raw: unknown,
  allowed: readonly T[],
  fallback: T,
): T {
  if (typeof raw !== "string") return fallback;
  return (allowed as readonly string[]).includes(raw) ? (raw as T) : fallback;
}

/** tab 与 status 同构，单独导出便于语义清晰。 */
export function parseTab<T extends string>(
  raw: unknown,
  allowed: readonly T[],
  fallback: T,
): T {
  return parseStatus(raw, allowed, fallback);
}

/** 自由字符串：修剪 + 截断；非字符串回落空串。 */
export function parseString(raw: unknown): string {
  if (typeof raw !== "string") return "";
  return raw.trim().slice(0, MAX_STRING_LENGTH);
}
