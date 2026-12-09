/** 列表键盘导航 hook：j/k 上下移动、x/空格 选中取消、a 全选、Esc 清除。
 *
 * 用于 memories 的编辑式键盘工作流。
 *
 * 四条硬约束（都是实测出来的旧实现缺陷）：
 *
 * 1. **opt-in**：默认 enabled=false。旧实现无条件监听 window keydown，
 *    /tasks 与 /audit 调了它却从不渲染任何选中态 —— 纯粹在吞用户的按键。
 *
 * 2. **只在焦点位于列表项上时接管**：旧实现只要焦点不在 INPUT/TEXTAREA 就
 *    无条件 preventDefault，导致
 *      - 焦点在「下一页」按钮上按 Space → 按钮不激活（WCAG 2.1.1）
 *      - 页面任意位置按 ArrowUp/ArrowDown → 键盘滚动失效
 *
 * 3. **选择集存稳定 ID，不存行下标**。旧实现用 `String(index)` 当 key，而页面侧
 *    存的是 `memory_id`：按 x 往 hook 的集合里写 "0"/"1"，页面按 memory_id 查不到，
 *    于是底栏显示「2 条已选」、两个 checkbox 都是 aria-checked=false、点「对比」
 *    无任何反应（实测）。两套 key 空间必须合并成一套。
 *
 * 4. **j/k 同时移动 DOM 焦点**。旧实现只改一个内部 `selectedIndex` 高亮，DOM 焦点
 *    留在原行：焦点在 row1 按 Enter 打开的是高亮的 row0（实测），且 50 行时按 End
 *    后高亮行在 top=6646 视口外、页面不滚动。现在高亮 == 焦点，并跟随滚动。
 *
 * 5. **行内的可交互后代不接管**。旧实现把焦点在 checkbox 上按 Space/Enter 也当成
 *    「切换行选中」，结果是不 toggle checkbox 反而打开详情（实测）。
 */

import { useCallback, useEffect, useRef, useState } from "react";

/** 标记列表项可被本 hook 接管键盘。 */
export const LIST_ITEM_ATTR = "data-list-item";

type Options = {
  /** 只有 true 时才接管 window keydown。默认 false：调用方必须显式声明。 */
  enabled?: boolean;
  /**
   * 列表项的稳定 ID 序列（与数据同序）。选择集用这些 ID 作 key。
   * 缺省时用 `String(index)` —— 只应出现在没有 ID 的临时列表里。
   */
  ids?: readonly string[];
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

/**
 * 焦点是否落在行内的**次要**控件上（checkbox / 链接 / 表单控件）。
 *
 * 这些元素有自己的原生键盘语义（Space/Enter 激活），本 hook 必须让路 ——
 * 否则「按 Space 选中记忆」会变成「按 Space 打开详情」。
 *
 * 行内的**主按钮**（`button:not([role="checkbox"])`）不算：它就是「这一行」的可操作
 * 区域，j/k/x/空格都应该对它生效，否则键盘流整条断掉（实测：改成真 button 后 x 与
 * j 都不再生效）。
 *
 * 用 target.closest 而不是「先找聚焦的列表项再比」：合成事件 / 影子 DOM 下
 * document.activeElement 可能不是 target 自己，比对会落空（单测就红在这）。
 */
function isInteractiveDescendant(target: HTMLElement | null): boolean {
  if (!target) return false;
  if (target.hasAttribute(LIST_ITEM_ATTR)) return false;
  const hit = target.closest(
    "button, a[href], input, select, textarea, summary, [role='checkbox']",
  );
  if (!hit) return false;
  // 主按钮：行自身的可操作区域，接管键盘
  if (hit instanceof HTMLButtonElement && hit.getAttribute("role") !== "checkbox") return false;
  return true;
}

/**
 * 焦点是否落在行内的**任意**控件上（含主按钮）。
 *
 * 空格用这个判定：主按钮上的空格必须是原生激活（打开详情）。
 */
function isAnyControl(target: HTMLElement | null): boolean {
  if (!target) return false;
  if (target.hasAttribute(LIST_ITEM_ATTR)) return false;
  return target.closest("button, a[href], input, select, textarea, summary, [role='checkbox']") != null;
}

/**
 * 把 DOM 焦点移到第 index 个列表项的**主操作控件**上，并让它滚进视口。
 *
 * 焦点目标不是 `<li>` 本身：`<li>` 现在是纯列表项（不挂 role / tabIndex ——
 * 挂上会被 axe 判 list + nested-interactive），行内可聚焦的是主按钮与 checkbox。
 * 优先找 `[data-list-item] > button:not([role="checkbox"])`，找不到再退回行内
 * 第一个可聚焦元素（兼容旧结构）。
 */
function focusItem(index: number): void {
  const items = document.querySelectorAll<HTMLElement>(`[${LIST_ITEM_ATTR}]`);
  const row = items[index];
  if (!row) return;
  const primary =
    row.querySelector<HTMLElement>('button:not([role="checkbox"]), a[href]') ??
    row.querySelector<HTMLElement>('button, [href], [tabindex]:not([tabindex="-1"])');
  const target = primary ?? row;
  target.focus({ preventScroll: true });
  target.scrollIntoView({ block: "nearest", inline: "nearest" });
}

export function useListKeyboardNavigation(totalItems: number, options: Options = {}) {
  const { enabled = false, ids } = options;
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());

  // 渲染闭包读到的 totalItems / selectedIndex / ids 用 ref 镜像，避免每次变化都
  // 重新挂 window 监听（挂卸监听本身会漏掉同一 tick 内的按键）。
  const totalRef = useRef(totalItems);
  const indexRef = useRef(selectedIndex);
  const idsRef = useRef(ids);
  totalRef.current = totalItems;
  indexRef.current = selectedIndex;
  idsRef.current = ids;

  /** 第 index 行的稳定 key：有 ids 用 ids[index]，否则退化成下标字符串。 */
  const keyAt = useCallback((index: number): string | null => {
    const list = idsRef.current;
    if (list) return list[index] ?? null;
    return String(index);
  }, []);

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
      // 行内的 checkbox / 按钮 / 链接：它们的 Space / Enter / 方向键归原生
      const onInner = onItem && isInteractiveDescendant(target);
      // 空格要更严格：主按钮上的空格是「打开详情」（原生），不能被当成「切换选中」
      const onControl = onItem && isAnyControl(target);

      const move = (next: number) => {
        setSelectedIndex(next);
        focusItem(next);
      };

      switch (e.key) {
        case "j":
        case "ArrowDown":
          if (!onItem || onInner) return;
          e.preventDefault();
          move(Math.min(index + 1, Math.max(0, total - 1)));
          break;
        case "k":
        case "ArrowUp":
          if (!onItem || onInner) return;
          e.preventDefault();
          move(Math.max(index - 1, 0));
          break;
        case "Home":
          if (!onItem || onInner) return;
          e.preventDefault();
          move(0);
          break;
        case "End":
          if (!onItem || onInner) return;
          e.preventDefault();
          move(Math.max(0, total - 1));
          break;
        case "x":
          // x 是「切换当前行选中」，焦点在行内的可交互后代上也仍然成立
          // （它不与任何原生语义冲突），但焦点必须在列表项范围内。
          if (!onItem) return;
          e.preventDefault();
          {
            const key = keyAt(index);
            if (key === null) return;
            setSelectedIds((prev) => {
              const next = new Set(prev);
              if (next.has(key)) next.delete(key);
              else next.add(key);
              return next;
            });
          }
          break;
        case " ":
          // 空格只在「焦点就在列表项自身上」时接管。行内的任何 button / 链接 /
          // checkbox / summary 上的空格都必须留给原生激活 —— 主按钮上的空格是
          // 「打开详情」，checkbox 上的是「toggle」。
          if (!onItem || onInner) return;
          if (onControl) return;
          e.preventDefault();
          {
            const key = keyAt(index);
            if (key === null) return;
            setSelectedIds((prev) => {
              const next = new Set(prev);
              if (next.has(key)) next.delete(key);
              else next.add(key);
              return next;
            });
          }
          break;
        case "a":
          // a = 全选当前页（与按钮「全选」同一份 ids）
          if (!onItem || onInner) return;
          e.preventDefault();
          {
            const list = idsRef.current;
            const all = list ? [...list] : Array.from({ length: total }, (_, i) => String(i));
            setSelectedIds(new Set(all));
          }
          break;
        case "Escape":
          // Escape 不 preventDefault：Radix 弹层靠它关闭，不能被本 hook 吞掉。
          setSelectedIds(new Set());
          break;
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [enabled, keyAt]);

  const selectAll = useCallback(() => {
    const list = idsRef.current;
    setSelectedIds(new Set(list ? [...list] : Array.from({ length: totalItems }, (_, i) => String(i))));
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
