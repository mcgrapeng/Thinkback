/** A2 回归：列表键盘导航 hook 不得吞掉页面的原生键盘行为。
 *
 * 旧实现对 `e.key === " "` 无条件 `e.preventDefault()`，且 j/k/ArrowUp/ArrowDown
 * 同样无条件拦截，只要焦点不在 INPUT/TEXTAREA 上。实测后果：
 *   - 焦点在「下一页」按钮上按 Space → 按钮不激活（Enter 可以）
 *   - /tasks 上按 ArrowDown → window.scrollY 不动（键盘滚动失效）
 *   - /tasks、/audit 调了这个 hook 但从不渲染选中态，纯属吞键
 *
 * 修法：hook 只在调用方「声明接管键盘」时生效（opt-in），且方向键/空格只在
 * 焦点确实位于列表项上时才 preventDefault。
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useListKeyboardNavigation } from "./use-list-keyboard-nav";

/**
 * 模拟一次 keydown，返回「默认行为是否被阻止」。
 *
 * 必须包在 act() 里：window 上的原生事件触发 setState，不包 act 的话 React 批处理
 * 还没 flush，renderHook 的 result.current 仍是旧值（这三个用例最初就红在这）。
 */
function press(key: string, target: HTMLElement | null = null): boolean {
  const event = new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true });
  if (target) Object.defineProperty(event, "target", { value: target, configurable: true });
  act(() => {
    window.dispatchEvent(event);
  });
  return event.defaultPrevented;
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("useListKeyboardNavigation 不得吞键（A2）", () => {
  it("未启用时（enabled 默认 false）任何键都不 preventDefault", () => {
    renderHook(() => useListKeyboardNavigation(50));
    const li = document.createElement("li");
    for (const key of [" ", "j", "k", "ArrowDown", "ArrowUp", "x", "Home", "End", "Escape"]) {
      expect(press(key, li), `key=${JSON.stringify(key)}`).toBe(false);
    }
  });

  it("启用后，空格在按钮上不 preventDefault（按钮必须能激活）", () => {
    renderHook(() => useListKeyboardNavigation(50, { enabled: true }));
    const button = document.createElement("button");
    expect(press(" ", button)).toBe(false);
  });

  it("启用后，方向键在非列表项上不 preventDefault（页面必须能滚动）", () => {
    renderHook(() => useListKeyboardNavigation(50, { enabled: true }));
    const div = document.createElement("div");
    expect(press("ArrowDown", div)).toBe(false);
    expect(press("ArrowUp", div)).toBe(false);
  });

  it("启用后，焦点在输入框内一律不拦截", () => {
    renderHook(() => useListKeyboardNavigation(50, { enabled: true }));
    const input = document.createElement("input");
    for (const key of [" ", "j", "k", "ArrowDown", "x"]) {
      expect(press(key, input), `key=${JSON.stringify(key)}`).toBe(false);
    }
  });

  it("启用后，焦点在列表项上才接管方向键与 j/k", () => {
    renderHook(() => useListKeyboardNavigation(50, { enabled: true }));
    const li = document.createElement("li");
    li.setAttribute("data-list-item", "true");
    expect(press("ArrowDown", li)).toBe(true);
    expect(press("j", li)).toBe(true);
    expect(press("k", li)).toBe(true);
  });

  it("启用后，焦点在列表项上才接管空格（切换选中）", () => {
    const { result } = renderHook(() => useListKeyboardNavigation(50, { enabled: true }));
    const li = document.createElement("li");
    li.setAttribute("data-list-item", "true");

    expect(press(" ", li)).toBe(true);
    expect(result.current.selectedIds.has("0")).toBe(true);

    expect(press(" ", li)).toBe(true);
    expect(result.current.selectedIds.has("0")).toBe(false);
  });

  it("j/k 移动高亮索引，且不越界", () => {
    const { result } = renderHook(() => useListKeyboardNavigation(3, { enabled: true }));
    const li = document.createElement("li");
    li.setAttribute("data-list-item", "true");

    press("j", li);
    expect(result.current.selectedIndex).toBe(1);
    press("j", li);
    press("j", li);
    expect(result.current.selectedIndex).toBe(2); // 夹在上界
    press("k", li);
    expect(result.current.selectedIndex).toBe(1);
    press("k", li);
    press("k", li);
    expect(result.current.selectedIndex).toBe(0); // 夹在下界
  });

  it("x 在列表项上切换选中，Escape 清空", () => {
    const { result } = renderHook(() => useListKeyboardNavigation(50, { enabled: true }));
    const li = document.createElement("li");
    li.setAttribute("data-list-item", "true");

    press("x", li);
    expect(result.current.selectedIds.has("0")).toBe(true);
    press("Escape", li);
    expect(result.current.selectedIds.size).toBe(0);
  });

  it("totalItems 为 0 时 j 不产生 -1 索引", () => {
    const { result } = renderHook(() => useListKeyboardNavigation(0, { enabled: true }));
    const li = document.createElement("li");
    li.setAttribute("data-list-item", "true");
    press("j", li);
    press("End", li);
    expect(result.current.selectedIndex).toBe(0);
  });

  it("selectAll 只选中 totalItems 个，不多选", () => {
    const { result } = renderHook(() => useListKeyboardNavigation(3, { enabled: true }));
    act(() => result.current.selectAll());
    expect(result.current.selectedIds.size).toBe(3);
    expect([...result.current.selectedIds].sort()).toEqual(["0", "1", "2"]);
  });

  it("不再持有无人读取的 lastSelectedRef 行为（setSelectedIds 外部可写）", () => {
    const { result } = renderHook(() => useListKeyboardNavigation(5, { enabled: true }));
    act(() => result.current.setSelectedIds(new Set(["4"])));
    expect(result.current.selectedIds.has("4")).toBe(true);
  });
});
