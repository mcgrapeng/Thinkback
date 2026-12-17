/** 模态期间锁住 <html> 的滚动，并给背景加 aria-hidden。
 *
 * 两个问题，同一个根因：
 *
 * 1. **背景滚动穿透**（P1）
 *    Radix Dialog 只锁 body：`body[data-scroll-locked="1"] { overflow: hidden }`。
 *    但 <html> 的 overflow-y 仍是 visible，而真正滚动的是文档（html>body）。
 *    实测：移动端打开导航抽屉后，`window.scrollBy(0, 230)` 把 scrollY 从
 *    200 推到 430；真实滚轮事件把 500 推到 800 —— 背景在抽屉后面继续滚。
 *    浏览器里 Radix 依赖的 react-remove-scroll 会给 body 打上
 *    `data-scroll-locked` 与 `pointer-events: none`，但 html 不在它的管辖内。
 *
 * 2. **读屏会读穿背景**（P2）
 *    打开抽屉后 `#root` 的 aria-hidden 仍是 null —— 读屏用户能读到抽屉
 *    背后的全部内容。Radix 1.1.23 的 Content 不设 aria-modal（我们在
 *    sheet.tsx 里手写了），但更关键的是它不做 hideOthers。
 *
 * 这里用一个 MutationObserver 监听 body 的 data-scroll-locked：
 * Radix 打开 → body 打标记 → 我们同步锁 html 并给 #root 加 aria-hidden；
 * Radix 关闭 → body 去标记 → 我们解锁。因为 Radix 是同步打标记的，
 * 第一个 paint 之前就能完成，不会有一帧没锁的窗口。
 *
 * 用 MutationObserver 而不是拦截 Radix 的 open 事件：模态有多个入口
 * （Dialog / Sheet / AlertDialog / CommandPalette），监听标记是唯一能覆盖
 * 全部入口的做法。
 */

import { useEffect } from "react";

/** 被 Radix 用来标记「模态已打开」的属性。 */
const LOCK_ATTR = "data-scroll-locked";

/** 应用根节点：背景内容都在这里面。 */
const APP_ROOT_ID = "root";

export function useModalScrollLock() {
  useEffect(() => {
    const body = document.body;
    const root = document.getElementById(APP_ROOT_ID);
    let locked = false;

    const apply = (next: boolean) => {
      if (next === locked) return;
      locked = next;
      const html = document.documentElement;
      if (next) {
        // 记录原始值，关闭时原样还原（用户可能有自定义样式）。
        html.dataset.scrollLockedPrevOverflow = html.style.overflowY;
        html.style.overflowY = "hidden";
        if (root) root.setAttribute("aria-hidden", "true");
      } else {
        html.style.overflowY = html.dataset.scrollLockedPrevOverflow ?? "";
        delete html.dataset.scrollLockedPrevOverflow;
        root?.removeAttribute("aria-hidden");
      }
    };

    const sync = () => {
      apply(body.hasAttribute(LOCK_ATTR));
    };

    const observer = new MutationObserver(sync);
    observer.observe(body, {
      attributes: true,
      attributeFilter: [LOCK_ATTR],
    });

    // 挂载时同步一次：处理「组件在模态已打开后才挂载」的情况。
    sync();

    return () => {
      observer.disconnect();
      // 卸载时必须解锁：否则路由切换把 Layout 换掉后，html 会永远 overflow:hidden。
      apply(false);
    };
  }, []);
}
