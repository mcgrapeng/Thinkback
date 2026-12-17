/** 浮层关闭后把焦点还给打开它的那个元素。
 *
 * 为什么需要它：Radix 的 `triggerRef` 只有在用 `<DialogTrigger>` / `<SheetTrigger>`
 * 时才被填上。治理台里所有浮层都是「受控 state 打开」（`open={x !== null}`），
 * 触发按钮在页面代码里，不在 Radix 的 Trigger 里 —— 于是 triggerRef 是空的，
 * 关闭后焦点掉到 `<body>`（实测：命令面板 Esc → activeElement === BODY；
 * 记忆对比 Sheet Esc → 同样掉到 BODY）。
 *
 * 后果不只是「焦点没了」：焦点在 body 上时，键盘用户的下一个 Tab 从页面最
 * 开头开始，屏幕阅读器也失去了上下文锚点。WCAG 2.4.3 要求焦点顺序可预测，
 * WCAG 2.4.7 要求有可见焦点 —— 两头都落空。
 *
 * 用法：
 * ```tsx
 * const returnFocus = useReturnFocus();
 * const open = () => { returnFocus.remember(); setOpen(true); };
 * const close = () => { setOpen(false); returnFocus.restore(); };
 * ```
 */

import { useCallback, useRef } from "react";

export type ReturnFocus = {
  /** 记住当前焦点元素（调用时机：打开浮层之前）。 */
  remember: () => void;
  /** 把焦点还给记住的元素（调用时机：关闭浮层之后）。 */
  restore: () => void;
};

export function useReturnFocus(): ReturnFocus {
  const ref = useRef<HTMLElement | null>(null);

  const remember = useCallback(() => {
    ref.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  }, []);

  const restore = useCallback(() => {
    const target = ref.current;
    ref.current = null;
    if (!target) return;
    // 元素可能已经卸载（翻页 / 筛选重渲染）—— focus() 抛错或静默失败，
    // 这里先确认它还在文档里。
    if (!target.isConnected) return;
    // 等一帧：浮层卸载与焦点归还之间如果连着做，浏览器会把焦点交给
    // 正在卸载的节点，最后仍然落到 body。
    requestAnimationFrame(() => {
      if (!target.isConnected) return;
      target.focus();
    });
  }, []);

  return { remember, restore };
}
