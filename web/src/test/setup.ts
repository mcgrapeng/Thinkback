import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

// jsdom 不实现 scrollIntoView / scrollTo：use-list-keyboard-nav 移动焦点时要调
// scrollIntoView（50 行列表按 End 后末行必须在视口内），不 stub 的话测试里会抛
// TypeError，而生产环境根本不会走到这个分支 —— 假失败。
if (!Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = function scrollIntoView(): void {};
}

// jsdom 不实现 matchMedia：@appica/ui-react 的 useReducedMotion / useMediaQuery
// 用 useSyncExternalStore 订阅 matchMedia(query).addEventListener。空壳同样返回
// matches=false（即默认动效开启），组件在 jsdom 里按「无偏好」渲染。
if (!window.matchMedia) {
  window.matchMedia = (query: string) =>
    ({
      matches: false,
      media: query,
      onchange: null,
      addListener() {},
      removeListener() {},
      addEventListener() {},
      removeEventListener() {},
      dispatchEvent() {
        return false;
      },
    }) as MediaQueryList;
}

// 测试固定跑中文界面：i18next 首次初始化读 navigator.language，而 jsdom 的默认值
// 是 en-US —— 不钉住的话，整套断言中文文案的用例（status-badge / empty-state /
// semantics-consistency …）都会变英文而红。必须在 import "@/lib/i18n" 之前设好。
Object.defineProperty(window.navigator, "language", {
  value: "zh-CN",
  configurable: true,
});
// 每个用例都从「没选过语言」起步，避免 localStorage 在文件之间串。
window.localStorage.removeItem("thinkback-admin-locale");
// 初始化 i18next（resources 注册与 <html lang> 同步都在这份模块里）。
await import("@/lib/i18n");

afterEach(() => {
  cleanup();
});
