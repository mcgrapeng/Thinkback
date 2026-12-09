/** 点击意图判定：区分「点一下」与「拖选 / 右键 / 修饰键点击」。

 * 旧实现里记忆行的 onClick 无条件打开详情抽屉，于是：
 *   - 在行内拖选一段文字准备复制 → 抽屉直接盖上来（实测 selection 有内容且 drawer 打开）；
 *   - 右键菜单 / 中键新标签页打开 → 也会触发。
 *
 * 这类判断在多处都要用，抽成纯函数便于单测。
 */

/** 只接受「主键、无修饰键」的点击。 */
export function isPlainClick(event: {
  button?: number;
  metaKey?: boolean;
  ctrlKey?: boolean;
  shiftKey?: boolean;
  altKey?: boolean;
}): boolean {
  // button 缺省视为 0（合成事件 / 测试里的 MouseEvent 可能不带）
  if ((event.button ?? 0) !== 0) return false;
  return !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey;
}

/** 当前是否存在非空的文本选区。 */
export function hasTextSelection(): boolean {
  if (typeof window === "undefined") return false;
  return (window.getSelection()?.toString() ?? "") !== "";
}

/** 综合判定：这次点击是否表示「打开这一行」。 */
export function shouldOpenOnClick(event: Parameters<typeof isPlainClick>[0]): boolean {
  return isPlainClick(event) && !hasTextSelection();
}
