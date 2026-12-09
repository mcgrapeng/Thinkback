/** 路由级文档标题。
 *
 * 旧实现 7 条路由的 `document.title` 恒为「Thinkback 记忆治理台」（实测），用户
 * 多开标签页时无法分辨，也无法把带标题的链接发给别人。
 */
import { useEffect } from "react";

export const APP_NAME = "Thinkback 记忆治理台";

/** 拼接「页面名 · 应用名」；页面名为空时只回应用名。 */
export function pageTitle(page: string): string {
  const trimmed = page.trim();
  return trimmed ? `${trimmed} · ${APP_NAME}` : APP_NAME;
}

/** 挂载时设置 document.title，卸载时恢复。 */
export function useDocumentTitle(page: string): void {
  useEffect(() => {
    const previous = document.title;
    document.title = pageTitle(page);
    return () => {
      document.title = previous;
    };
  }, [page]);
}
