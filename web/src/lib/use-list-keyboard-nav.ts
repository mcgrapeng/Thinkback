/** 列表键盘导航 hook：j/k 上下移动、x/空格 选中取消、a 全选、Esc 清除。
 *
 * 用于 memories / tasks / audit 的编辑式键盘工作流。
 * 返回 selectedIndex（当前高亮）和 selectedIds（多选集合）。
 *
 * 两条硬约束（都是实测出来的旧实现缺陷）：
 *
 * 1. **opt-in**：默认 enabled=false。旧实现无条件监听 window keydown，
 *    /tasks 与 /audit 调了它却从不渲染任何选中态 —— 纯粹在吞用户的按键。
 *
 * 2. **只在焦点位于列表项上时接管**：旧实现只要焦点不在 INPUT/TEXTAREA 就
 *    无条件 preventDefault，导致
 *      - 焦点在「下一页」按钮上按 Space → 按钮不激活（WCAG 2.1.1 违反）
 *      - 页面任意位置按 ArrowUp/ArrowDown → 键盘滚动失效
 *    现在以 `data-list-item` 属性判定「焦点确实在列表项上」。
 */

import { useCallback, useEffect, useRef, useState } from "react";

/** 标记列表项可被本 hook 接管键盘。 */
export const LIST_ITEM_ATTR = "data-list-item";

type Options = {
  /** 只有 true 时才接管 window keydown。默认 false：调用方必须显式声明。 */
  enabled?: boolean;
};

function isTextEntry(target: HTMLElement | null): boolean {
  if (!target) return false;
  return (
    target.tagName === "INPUT" ||
    target.tagName === "TEXTAREA" ||
    target.tagName === "SELECT" ||
    target.isContentEditable
  );
}

/** 焦点是否位于本 hook 管理的列表项上（含其内部的后代）。 */
function isOnListItem(target: HTMLElement | null): boolean {
  return target?.closest?.(`[${LIST_ITEM_ATTR}]`) != null;
}

export function useListKeyboardNavigation(totalItems: number, options: Options = {}) {
  const { enabled = false } = options;
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());

  // 渲染闭包读到的 totalItems / selectedIndex 用 ref 镜像，避免每次变化都
  // 重新挂 window 监听（挂卸监听本身会漏掉同一 tick 内的按键）。
  const totalRef = useRef(totalItems);
  const indexRef = useRef(selectedIndex);
  totalRef.current = totalItems;
  indexRef.current = selectedIndex;

  useEffect(() => {
    if (!enabled) return;
    const handler = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      // 文本输入类一律让路（SELECT 也算：Radix Select 用方向键移动高亮项）
      if (isTextEntry(target)) return;
      // 带修饰键的组合（⌘K / Ctrl+R / Alt+← …）不接管
      if (e.metaKey || e.ctrlKey || e.altKey) return;

      const total = totalRef.current;
      const index = indexRef.current;
      const onItem = isOnListItem(target);

      switch (e.key) {
        case "j":
        case "ArrowDown":
          if (!onItem) return;
          e.preventDefault();
          setSelectedIndex((i) => Math.min(i + 1, Math.max(0, total - 1)));
          break;
        case "k":
        case "ArrowUp":
          if (!onItem) return;
          e.preventDefault();
          setSelectedIndex((i) => Math.max(i - 1, 0));
          break;
        case "Home":
          if (!onItem) return;
          e.preventDefault();
          setSelectedIndex(0);
          break;
        case "End":
          if (!onItem) return;
          e.preventDefault();
          setSelectedIndex(Math.max(0, total - 1));
          break;
        case "x":
          if (!onItem) return;
          e.preventDefault();
          setSelectedIds((prev) => {
            const next = new Set(prev);
            const key = String(index);
            if (next.has(key)) next.delete(key);
            else next.add(key);
            return next;
          });
          break;
        case " ":
          // 空格在列表项上才接管：按钮 / 链接 / summary 上的空格必须留给原生激活。
          if (!onItem) return;
          e.preventDefault();
          setSelectedIds((prev) => {
            const next = new Set(prev);
            const key = String(index);
            if (next.has(key)) next.delete(key);
            else next.add(key);
            return next;
          });
          break;
        case "Escape":
          // Escape 不 preventDefault：Radix 弹层靠它关闭，不能被本 hook 吞掉。
          setSelectedIds(new Set());
          break;
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [enabled]);

  const selectAll = useCallback(() => {
    setSelectedIds(new Set(Array.from({ length: totalItems }, (_, i) => String(i))));
  }, [totalItems]);

  const clearSelection = useCallback(() => setSelectedIds(new Set()), []);

  return {
    selectedIndex,
    setSelectedIndex,
    selectedIds,
    setSelectedIds,
    selectAll,
    clearSelection,
  };
}
