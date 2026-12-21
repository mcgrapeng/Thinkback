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

afterEach(() => {
  cleanup();
});
