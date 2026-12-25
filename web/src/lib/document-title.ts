/** 路由级文档标题。
 *
 * 旧实现 7 条路由的 `document.title` 恒为「Thinkback 记忆治理台」（实测），用户
 * 多开标签页时无法分辨，也无法把带标题的链接发给别人。
 */
import { useEffect } from "react";
import { useTranslation } from "react-i18next";

/** 应用名（中文原文即 i18n key）。 */
export const APP_NAME = "Thinkback 记忆治理台";

/** 拼接「页面名 · 应用名」；页面名为空时只回应用名。
 *
 * 入参照旧是中文页面名（与侧栏 label 同名），这里统一过翻译 —— 调用点保持
 * `useDocumentTitle("总览")` 这种可读写法，切语言时标题自动跟着变。
 */
export function pageTitle(page: string, t: (key: string) => string): string {
  const trimmed = t(page).trim();
  return trimmed ? `${trimmed} · ${t(APP_NAME)}` : t(APP_NAME);
}

/** 挂载时设置 document.title，卸载时恢复。切语言会重算（t 变化触发 effect）。 */
export function useDocumentTitle(page: string): void {
  const { t } = useTranslation();
  useEffect(() => {
    const previous = document.title;
    document.title = pageTitle(page, t);
    return () => {
      document.title = previous;
    };
  }, [page, t]);
}
