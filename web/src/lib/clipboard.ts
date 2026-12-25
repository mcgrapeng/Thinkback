/** 剪贴板统一入口。
 *
 * 旧实现 4 处各自写 `navigator.clipboard?.writeText(text).then(...)`：
 *   - `clipboard` 为 undefined（非安全上下文 / 老浏览器）时静默无反应 —— 用户点了
 *     「复制」什么都没发生，也没有错误提示；
 *   - 只有 memory-detail 写了 reject 分支，其余三处把异常变成 unhandled rejection。
 *
 * 这里统一成「永不抛错、永远给出结果」：调用方据返回值决定 toast。
 */
import i18n from "@/lib/i18n";

export type CopyOutcome = "copied" | "unavailable" | "denied";

/** 把文本写进剪贴板。永不抛错。 */
export async function copyText(text: string): Promise<CopyOutcome> {
  const clipboard = typeof navigator === "undefined" ? undefined : navigator.clipboard;
  if (!clipboard?.writeText) return "unavailable";
  try {
    await clipboard.writeText(text);
    return "copied";
  } catch {
    // 权限被拒 / 文档未聚焦 / 非安全上下文
    return "denied";
  }
}

/** 失败时的用户可读原因。 */
export function copyFailureMessage(outcome: CopyOutcome): string {
  return outcome === "unavailable"
    ? i18n.t("复制失败：当前浏览器不支持剪贴板")
    : i18n.t("复制失败：浏览器拒绝访问剪贴板");
}
