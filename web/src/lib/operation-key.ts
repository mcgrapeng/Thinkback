/** 治理操作的幂等键。
 *
 * 旧实现 `form.operation_id.trim() || \`${prefix}-${Date.now()}\``：每次点击都拿到
 * 一个新的毫秒时间戳，于是连点两次「确认执行」发出**两个不同的 operation_id** ——
 * 后端按「同一 operation_id 合并到同一后台任务」实现幂等，所以两次都会真执行
 * （实测两次提交 body 里的 operation_id / request_id 各不相同）。而 UI 文案写着
 * 「相同 ID 重提会复用任务不会重复执行」，与实际行为不符。
 *
 * 修法：默认键在**表单内容变化时**生成一次，同一份内容重复提交拿到同一个键。
 * 用户手填的值优先（那是显式的幂等意图）。
 */

/** 幂等键与表单内容的指纹。 */
export type OperationKeyState = { key: string; fingerprint: string };

/**
 * 算出一份稳定指纹：参与指纹的字段用 `|` 连接。
 *
 * 不含时间戳、不含随机量 —— 同样的字段内容永远得到同样的指纹。
 */
export function operationFingerprint(fields: readonly (string | number | boolean | undefined)[]): string {
  return fields.map((field) => (field === undefined ? "" : String(field))).join("|");
}

/**
 * 取本次提交应使用的幂等键。
 *
 * @param explicit 用户手填的 operation_id（留空 = 自动生成）
 * @param prefix 自动键的前缀，如 `admin-del`
 * @param fingerprint 当前表单内容指纹
 * @param state 上一次返回的状态（无则传 null）
 * @param seed 生成新键用的随机源；默认 `Date.now()` + 随机后缀
 * @returns 键 + 需要回写进 state 的新状态
 */
export function nextOperationKey(
  explicit: string,
  prefix: string,
  fingerprint: string,
  state: OperationKeyState | null,
  seed: string = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`,
): { key: string; state: OperationKeyState } {
  const trimmed = explicit.trim();
  if (trimmed) return { key: trimmed, state: { key: trimmed, fingerprint } };
  // 同一份内容重复提交 → 复用上次的键（真正的幂等）
  if (state && state.fingerprint === fingerprint) return { key: state.key, state };
  // 内容变了 → 换新键，否则「删除 A」之后「删除 B」会被后端合并掉
  const key = `${prefix}-${seed}`;
  return { key, state: { key, fingerprint } };
}
