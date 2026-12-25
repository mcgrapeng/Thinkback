/** 管理台国际化（简体中文 / English）。
 *
 * 中文是源语言：`t("中文原文")` 里的中文既是 key 也是 zh-CN 的译文 ——
 * 没有单独的 zh-CN 资源文件（i18next 缺 key 时原样返回 key，正是要的行为）。
 * `locales/en.ts` 只放英文译文，**值里不得出现任何汉字**（见 i18n.test.ts）。
 *
 * 语言怎么定：localStorage 的显式选择 > navigator.language（zh* → zh-CN，其余 → en）。
 * 显式选择写回 localStorage，并同步 `<html lang>`（读屏与浏览器排版都看它）。
 */

import i18n from "i18next";
import { initReactI18next } from "react-i18next";

import en from "@/locales/en";

export const LOCALE_STORAGE_KEY = "thinkback-admin-locale";

export const SUPPORTED_LOCALES = ["zh-CN", "en"] as const;
export type Locale = (typeof SUPPORTED_LOCALES)[number];

function isLocale(value: unknown): value is Locale {
  return typeof value === "string" && (SUPPORTED_LOCALES as readonly string[]).includes(value);
}

/** 首次进入时选哪套语言：显式选择 > 浏览器语言（zh* → 中文，其余 → 英文）。 */
export function resolveInitialLocale(): Locale {
  if (typeof window === "undefined") return "zh-CN";
  try {
    const stored = window.localStorage.getItem(LOCALE_STORAGE_KEY);
    if (isLocale(stored)) return stored;
  } catch {
    // 隐私模式下 localStorage 会抛错：退到浏览器语言。
  }
  const navigatorLanguage = (window.navigator.language ?? "").toLowerCase();
  return navigatorLanguage.startsWith("zh") ? "zh-CN" : "en";
}

/** 把当前语言写到 `<html lang>`：读屏、断字与浏览器排版都以它为输入。 */
function applyDocumentLang(locale: string): void {
  if (typeof document !== "undefined" && document.documentElement.lang !== locale) {
    document.documentElement.lang = locale;
  }
}

void i18n.use(initReactI18next).init({
  resources: { en: { translation: en } },
  lng: resolveInitialLocale(),
  fallbackLng: "zh-CN",
  // 自然语言 key（中文原文即 key）：不能让 i18next 把句子里的标点当命名空间分隔符。
  keySeparator: false,
  nsSeparator: false,
  interpolation: { escapeValue: false },
  initImmediate: false,
});

applyDocumentLang(i18n.language);
i18n.on("languageChanged", applyDocumentLang);

/** 当前语言（zh-CN / en）。 */
export function currentLocale(): Locale {
  return isLocale(i18n.language) ? i18n.language : "zh-CN";
}

/** 切换语言：写回 localStorage，并同步 `<html lang>`（i18next 会触发重渲染）。 */
export function setLocale(locale: Locale): void {
  void i18n.changeLanguage(locale);
  try {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, locale);
  } catch {
    // 隐私模式写不进去就算了：本次会话仍然生效。
  }
}

export default i18n;
