/** 列表键盘导航 hook 回归。
 *
 * 四个实测缺陷：
 *
 * 1. 吞键：旧实现对空格 / 方向键无条件 preventDefault —— 焦点在「下一页」按钮上按
 *    Space 不激活、在 /tasks 上按 ArrowDown 页面不滚动。
 *
 * 2. 两套 key 空间：hook 用 `String(index)` 而页面用 memory_id。按 x 往 hook 集合里
 *    写 "0"/"1"，页面按 memory_id 查不到 → 底栏「2 条已选」但两个 checkbox 都是
 *    aria-checked=false，点「对比」无反应。
 *
 * 3. j/k 只改高亮不改 DOM 焦点：焦点在 row1 按 Enter 打开的是高亮的 row0；50 行时
 *    按 End 后高亮行在 top=6646 视口外、页面不滚动。
 *
 * 4. 行内可交互后代被误接管：焦点在 checkbox 上按 Space/Enter → 不 toggle 反而
 *    打开详情。
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useListKeyboardNavigation } from "./use-list-keyboard-nav";

/**
 * 模拟一次 keydown，返回「默认行为是否被阻止」。
 *
 * 必须包在 act() 里：window 上的原生事件触发 setState，不包 act 的话 React 批处理
 * 还没 flush，renderHook 的 result.current 仍是旧值。
 */
function press(key: string, target: HTMLElement | null = null): boolean {
  const event = new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true });
  if (target) Object.defineProperty(event, "target", { value: target, configurable: true });
  act(() => {
    window.dispatchEvent(event);
  });
  return event.defaultPrevented;
}

/** 造一个带 data-list-item 的列表项并挂到 document 上。 */
function makeItem(id?: string): HTMLElement {
  const li = document.createElement("li");
  li.setAttribute("data-list-item", "true");
  li.tabIndex = 0;
  if (id) li.dataset.id = id;
  document.body.appendChild(li);
  return li;
}

/** 造一个列表项内部的 checkbox。 */
function makeInnerButton(item: HTMLElement): HTMLElement {
  const button = document.createElement("button");
  button.setAttribute("role", "checkbox");
  item.appendChild(button);
  return button;
}

afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = "";
});

describe("不得吞键", () => {
  it("未启用时（enabled 默认 false）任何键都不 preventDefault", () => {
    renderHook(() => useListKeyboardNavigation(50));
    const li = makeItem();
    for (const key of [" ", "j", "k", "ArrowDown", "ArrowUp", "x", "Home", "End", "Escape", "a"]) {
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
    for (const key of [" ", "j", "k", "ArrowDown", "x", "a"]) {
      expect(press(key, input), `key=${JSON.stringify(key)}`).toBe(false);
    }
  });

  it("启用后，焦点在列表项上才接管方向键与 j/k", () => {
    renderHook(() => useListKeyboardNavigation(50, { enabled: true }));
    const li = makeItem();
    expect(press("ArrowDown", li)).toBe(true);
    expect(press("j", li)).toBe(true);
    expect(press("k", li)).toBe(true);
  });
});

describe("行内的可交互后代不被接管（checkbox / 按钮 / 链接）", () => {
  it("焦点在行内 checkbox 上按空格 → 不接管（留给原生 toggle）", () => {
    const { result } = renderHook(() =>
      useListKeyboardNavigation(2, { enabled: true, ids: ["m0", "m1"] }),
    );
    const li = makeItem("m0");
    const checkbox = makeInnerButton(li);

    expect(press(" ", checkbox)).toBe(false);
    expect(result.current.selectedIds.size).toBe(0);
  });

  it("焦点在行内 checkbox 上按 j/k → 接管并移动（方向键无原生语义）", () => {
    const { result } = renderHook(() =>
      useListKeyboardNavigation(2, { enabled: true, ids: ["m0", "m1"] }),
    );
    const li = makeItem("m0");
    const checkbox = makeInnerButton(li);

    // 旧行为：checkbox 上按 j 完全没反应 —— 用户会以为键盘坏了。
    // 方向键在 checkbox / 链接上没有原生语义，让路只会让键盘流断掉。
    expect(press("j", checkbox)).toBe(true);
    expect(result.current.selectedIndex).toBe(1);
  });

  it("焦点在行内 checkbox 上按 x → 仍然切换选中（不与原生语义冲突）", () => {
    const { result } = renderHook(() =>
      useListKeyboardNavigation(2, { enabled: true, ids: ["m0", "m1"] }),
    );
    const li = makeItem("m0");
    const checkbox = makeInnerButton(li);

    expect(press("x", checkbox)).toBe(true);
    expect(result.current.selectedIds.has("m0")).toBe(true);
  });

  it("焦点就在列表项自身上按空格 → 接管（切换选中）", () => {
    const { result } = renderHook(() =>
      useListKeyboardNavigation(2, { enabled: true, ids: ["m0", "m1"] }),
    );
    const li = makeItem("m0");

    expect(press(" ", li)).toBe(true);
    expect(result.current.selectedIds.has("m0")).toBe(true);
    expect(press(" ", li)).toBe(true);
    expect(result.current.selectedIds.has("m0")).toBe(false);
  });
});

describe("行内的主按钮（不是 checkbox 的那个）仍然接管 j/k/x", () => {
  // <li> 现在是纯列表项（axe: list + nested-interactive），行内可聚焦的是主按钮与
  // checkbox。主按钮就是「这一行」的可操作区域 —— 若把它当成「可交互后代」让路，
  // 键盘流整条断掉（实测：改成真 button 后 x 与 j 都不再生效）。
  function makePrimary(item: HTMLElement): HTMLElement {
    const button = document.createElement("button");
    button.setAttribute("aria-label", "打开记忆");
    item.appendChild(button);
    return button;
  }

  it("焦点在主按钮上按 j → 移动高亮", () => {
    const { result } = renderHook(() =>
      useListKeyboardNavigation(2, { enabled: true, ids: ["m0", "m1"] }),
    );
    const li = makeItem("m0");
    const primary = makePrimary(li);

    expect(press("j", primary)).toBe(true);
    expect(result.current.selectedIndex).toBe(1);
  });

  it("焦点在主按钮上按 x → 切换选中", () => {
    const { result } = renderHook(() =>
      useListKeyboardNavigation(2, { enabled: true, ids: ["m0", "m1"] }),
    );
    const li = makeItem("m0");
    const primary = makePrimary(li);

    expect(press("x", primary)).toBe(true);
    expect(result.current.selectedIds.has("m0")).toBe(true);
  });

  it("焦点在主按钮上按空格 → 不接管（空格是原生「打开详情」）", () => {
    const { result } = renderHook(() =>
      useListKeyboardNavigation(2, { enabled: true, ids: ["m0", "m1"] }),
    );
    const li = makeItem("m0");
    const primary = makePrimary(li);

    expect(press(" ", primary)).toBe(false);
    expect(result.current.selectedIds.size).toBe(0);
  });
});

describe("选择集用稳定 ID（与页面共用同一 key 空间）", () => {
  it("x 写入的是 ids[index]，不是 String(index)", () => {
    const { result } = renderHook(() =>
      useListKeyboardNavigation(3, { enabled: true, ids: ["mem_a", "mem_b", "mem_c"] }),
    );
    const li = makeItem("mem_a");

    press("x", li);
    expect(result.current.selectedIds.has("mem_a")).toBe(true);
    expect(result.current.selectedIds.has("0")).toBe(false);
  });

  it("x 与 selectAll 写的是同一套 ID（页面按 memory_id 查得到）", () => {
    const { result } = renderHook(() =>
      useListKeyboardNavigation(3, { enabled: true, ids: ["mem_a", "mem_b", "mem_c"] }),
    );
    const li = makeItem("mem_a");
    press("x", li);

    act(() => result.current.selectAll());
    for (const id of ["mem_a", "mem_b", "mem_c"]) {
      expect(result.current.selectedIds.has(id), id).toBe(true);
    }
  });

  it("selectAll 只选 ids.length 个，不多选", () => {
    const { result } = renderHook(() =>
      useListKeyboardNavigation(3, { enabled: true, ids: ["a", "b", "c"] }),
    );
    act(() => result.current.selectAll());
    expect(result.current.selectedIds.size).toBe(3);
    expect([...result.current.selectedIds].sort()).toEqual(["a", "b", "c"]);
  });

  it("不传 ids 时退化成下标字符串（临时列表）", () => {
    const { result } = renderHook(() => useListKeyboardNavigation(3, { enabled: true }));
    const li = makeItem();
    press("x", li);
    expect(result.current.selectedIds.has("0")).toBe(true);
  });

  it("Escape 清空", () => {
    const { result } = renderHook(() =>
      useListKeyboardNavigation(2, { enabled: true, ids: ["a", "b"] }),
    );
    const li = makeItem("a");
    press("x", li);
    expect(result.current.selectedIds.size).toBe(1);
    press("Escape", li);
    expect(result.current.selectedIds.size).toBe(0);
  });

  it("Escape 在焦点不在列表里时不清空选择（避免模式错误）", () => {
    // 同一个键承担两种语义（关弹层 / 清选择）本身就是模式错误。
    // 限定在「焦点在列表项内」时清空：焦点在页面其它地方时 Escape 不动选择。
    const { result } = renderHook(() =>
      useListKeyboardNavigation(2, { enabled: true, ids: ["a", "b"] }),
    );
    const li = makeItem("a");
    press("x", li);
    expect(result.current.selectedIds.size).toBe(1);

    const outside = document.createElement("div");
    press("Escape", outside);
    expect(result.current.selectedIds.size).toBe(1);
  });

  it("弹层打开时（defaultPrevented）Escape 不清空选择", () => {
    // Radix 的 dismissable-layer 在 document 的 **capture 阶段**处理 Escape 并调
    // preventDefault（node_modules/@radix-ui/react-dismissable-layer/dist/index.mjs:91-99）。
    // 我们在冒泡阶段收到同一个事件，defaultPrevented 已是 true —— 此时 Escape
    // 属于「关弹层」，不能顺手把列表选择也清掉。
    const { result } = renderHook(() =>
      useListKeyboardNavigation(2, { enabled: true, ids: ["a", "b"] }),
    );
    const li = makeItem("a");
    press("x", li);
    expect(result.current.selectedIds.size).toBe(1);

    const event = new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });
    event.preventDefault(); // 模拟 Radix capture 阶段已处理
    act(() => {
      window.dispatchEvent(event);
    });
    expect(result.current.selectedIds.size).toBe(1);
  });

  it("setSelectedIds 外部可写（页面侧的 pruneSelection 依赖它）", () => {
    const { result } = renderHook(() =>
      useListKeyboardNavigation(5, { enabled: true, ids: ["a", "b", "c", "d", "e"] }),
    );
    act(() => result.current.setSelectedIds(new Set(["d"])));
    expect(result.current.selectedIds.has("d")).toBe(true);
  });
});

describe("j/k 同时移动 DOM 焦点（高亮 == 焦点）", () => {
  it("j 把 DOM 焦点移到下一行", () => {
    const items = [makeItem("m0"), makeItem("m1"), makeItem("m2")];
    renderHook(() => useListKeyboardNavigation(3, { enabled: true, ids: ["m0", "m1", "m2"] }));

    items[0]!.focus();
    press("j", items[0]);
    expect(document.activeElement).toBe(items[1]);
  });

  it("k 把 DOM 焦点移到上一行", () => {
    const items = [makeItem("m0"), makeItem("m1"), makeItem("m2")];
    renderHook(() => useListKeyboardNavigation(3, { enabled: true, ids: ["m0", "m1", "m2"] }));

    items[1]!.focus();
    press("k", items[1]);
    expect(document.activeElement).toBe(items[0]);
  });

  it("End / Home 移动焦点到末行 / 首行", () => {
    const items = [makeItem("m0"), makeItem("m1"), makeItem("m2")];
    renderHook(() => useListKeyboardNavigation(3, { enabled: true, ids: ["m0", "m1", "m2"] }));

    items[0]!.focus();
    press("End", items[0]);
    expect(document.activeElement).toBe(items[2]);
    press("Home", items[2]);
    expect(document.activeElement).toBe(items[0]);
  });

  it("j/k 不越界", () => {
    const { result } = renderHook(() =>
      useListKeyboardNavigation(3, { enabled: true, ids: ["m0", "m1", "m2"] }),
    );
    const items = [makeItem("m0"), makeItem("m1"), makeItem("m2")];
    items[0]!.focus();

    press("j", items[0]);
    expect(result.current.selectedIndex).toBe(1);
    press("j", items[1]);
    press("j", items[2]);
    expect(result.current.selectedIndex).toBe(2);
    press("k", items[2]);
    expect(result.current.selectedIndex).toBe(1);
    press("k", items[1]);
    press("k", items[0]);
    expect(result.current.selectedIndex).toBe(0);
  });

  it("totalItems 为 0 时 j 不产生 -1 索引", () => {
    const { result } = renderHook(() => useListKeyboardNavigation(0, { enabled: true, ids: [] }));
    const li = makeItem();
    press("j", li);
    press("End", li);
    expect(result.current.selectedIndex).toBe(0);
  });

  it("移动焦点后调用 scrollIntoView（50 行时末行必须在视口内）", () => {
    const items = [makeItem("m0"), makeItem("m1")];
    const spies = items.map((el) => {
      const spy = vi.fn();
      el.scrollIntoView = spy as unknown as typeof el.scrollIntoView;
      return spy;
    });
    renderHook(() => useListKeyboardNavigation(2, { enabled: true, ids: ["m0", "m1"] }));

    items[0]!.focus();
    press("j", items[0]);
    // behavior: "instant" —— 全局 scroll-behavior:smooth 会把键盘导航变成
    // 1 秒滞后的平滑滚动（实测：80ms 间隔连按 j，第 3 次起焦点行在视口外）。
    expect(spies[1]).toHaveBeenCalledWith({
      block: "nearest",
      inline: "nearest",
      behavior: "instant",
    });
  });

  it("焦点落在行内的主按钮上，而不是 <li> 本身", () => {
    // <li> 是纯列表项（axe: list + nested-interactive），不可聚焦。
    const items = [makeItem("m0"), makeItem("m1")];
    const primaries = items.map((item) => {
      const button = document.createElement("button");
      button.setAttribute("aria-label", `打开 ${item.dataset.id}`);
      item.appendChild(button);
      return button;
    });
    renderHook(() => useListKeyboardNavigation(2, { enabled: true, ids: ["m0", "m1"] }));

    primaries[0]!.focus();
    press("j", primaries[0]);
    expect(document.activeElement).toBe(primaries[1]);
  });

  it("行内没有按钮时退回聚焦 <li> 本身（兼容旧结构）", () => {
    const items = [makeItem("m0"), makeItem("m1")];
    renderHook(() => useListKeyboardNavigation(2, { enabled: true, ids: ["m0", "m1"] }));

    items[0]!.focus();
    press("j", items[0]);
    expect(document.activeElement).toBe(items[1]);
  });

  it("行内只有 checkbox 时移动后焦点仍在 checkbox", () => {
    const items = [makeItem("m0"), makeItem("m1")];
    const checkboxes = items.map((item) => makeInnerButton(item));
    renderHook(() => useListKeyboardNavigation(2, { enabled: true, ids: ["m0", "m1"] }));

    checkboxes[0]!.focus();
    press("j", checkboxes[0]);
    // 焦点类型不中途变：在 checkbox 之间移动后焦点仍在 checkbox，
    // 否则下一步按空格会从「切换选中」变成「打开详情」。
    expect(document.activeElement).toBe(checkboxes[1]);
  });

  it("ids[index] 不存在时 x 不写入任何键（翻页后索引越界）", () => {
    const { result } = renderHook(() =>
      useListKeyboardNavigation(5, { enabled: true, ids: ["only-one"] }),
    );
    const li = makeItem("only-one");
    // 高亮索引推到 4，但 ids 只有 1 项
    for (let i = 0; i < 4; i++) press("j", li);
    press("x", li);
    expect(result.current.selectedIds.size).toBe(0);
  });
});

describe("当前行以 DOM 焦点为准（不是内部 state）", () => {
  // 旧实现用 `selectedIndex` state 记录当前行，但它只在 move() 里更新 ——
  // Tab 进列表、鼠标点某一行都不经过 move()，state 与真实焦点脱钩。
  // 实测：DOM 焦点在 row7 时按 x，选中的却是 row0；接着按 j，焦点跳到 row1
  // （期望 row8）。

  function makePrimary(item: HTMLElement): HTMLElement {
    const button = document.createElement("button");
    button.setAttribute("aria-label", `打开 ${item.dataset.id}`);
    item.appendChild(button);
    return button;
  }

  it("焦点在第 7 行时按 x → 选中第 7 行（不是第 0 行）", () => {
    const { result } = renderHook(() =>
      useListKeyboardNavigation(10, { enabled: true, ids: ["m0", "m1", "m2", "m3", "m4", "m5", "m6", "m7", "m8", "m9"] }),
    );
    const items = ["m0", "m1", "m2", "m3", "m4", "m5", "m6", "m7", "m8", "m9"].map(makeItem);
    const primaries = items.map(makePrimary);

    primaries[7]!.focus();
    press("x", primaries[7]!);

    expect(result.current.selectedIds.has("m7")).toBe(true);
    expect(result.current.selectedIds.has("m0")).toBe(false);
    expect(result.current.selectedIds.size).toBe(1);
  });

  it("焦点在第 7 行的 checkbox 上按 x → 选中第 7 行", () => {
    const { result } = renderHook(() =>
      useListKeyboardNavigation(10, { enabled: true, ids: ["m0", "m1", "m2", "m3", "m4", "m5", "m6", "m7", "m8", "m9"] }),
    );
    const items = ["m0", "m1", "m2", "m3", "m4", "m5", "m6", "m7", "m8", "m9"].map(makeItem);
    const checkboxes = items.map((item) => makeInnerButton(item));

    checkboxes[7]!.focus();
    press("x", checkboxes[7]!);

    expect(result.current.selectedIds.has("m7")).toBe(true);
    expect(result.current.selectedIds.has("m0")).toBe(false);
  });

  it("焦点在第 7 行时按 j → 焦点移到第 8 行（不是第 1 行）", () => {
    const items = ["m0", "m1", "m2", "m3", "m4", "m5", "m6", "m7", "m8", "m9"].map(makeItem);
    const primaries = items.map(makePrimary);
    renderHook(() =>
      useListKeyboardNavigation(10, { enabled: true, ids: ["m0", "m1", "m2", "m3", "m4", "m5", "m6", "m7", "m8", "m9"] }),
    );

    primaries[7]!.focus();
    press("j", primaries[7]!);
    expect(document.activeElement).toBe(primaries[8]);
  });

  it("焦点不在列表里时退回 state 镜像（合成事件场景）", () => {
    const { result } = renderHook(() =>
      useListKeyboardNavigation(3, { enabled: true, ids: ["a", "b", "c"] }),
    );
    const li = makeItem("a");
    // target 是列表项，但 document.activeElement 还在 body（合成事件）
    press("x", li);
    // 退回 indexRef（初值 0）→ 选第一个
    expect(result.current.selectedIds.has("a")).toBe(true);
  });
});

describe("a 全选", () => {
  it("焦点在列表项上按 a → 选中全部 ids", () => {
    const { result } = renderHook(() =>
      useListKeyboardNavigation(3, { enabled: true, ids: ["a", "b", "c"] }),
    );
    const li = makeItem("a");
    expect(press("a", li)).toBe(true);
    expect(result.current.selectedIds.size).toBe(3);
  });

  it("焦点不在列表项上按 a → 不接管（别吞掉输入框里的字母 a）", () => {
    const { result } = renderHook(() =>
      useListKeyboardNavigation(3, { enabled: true, ids: ["a", "b", "c"] }),
    );
    const div = document.createElement("div");
    expect(press("a", div)).toBe(false);
    expect(result.current.selectedIds.size).toBe(0);
  });
});

describe("隐藏的列表项不计入下标（桌面 / 移动两套 DOM）", () => {
  /**
   * 同一个列表在桌面与移动渲染**两套 DOM**（桌面行列表 hidden md:block，
   * 移动卡片 md:hidden），两套都带 data-list-item。如果把隐藏的那套也算进
   * 下标，50 行会变成 100 —— 焦点与选中全部指错行。
   *
   * jsdom 没有布局引擎，checkVisibility 不存在 —— 这里直接 stub 它，
   * 模拟「隐藏的那套」被排除。
   */
  it("checkVisibility 为 false 的项被排除在下标之外", () => {
    const original = HTMLElement.prototype.checkVisibility;
    const hidden = new Set<HTMLElement>();
    HTMLElement.prototype.checkVisibility = function (this: HTMLElement) {
      return !hidden.has(this);
    };
    try {
      const items = [makeItem("a"), makeItem("b"), makeItem("c")];
      // 前两个是「桌面那套」（隐藏），后一个是「移动那套」（可见）
      hidden.add(items[0]!);
      hidden.add(items[1]!);

      const { result } = renderHook(() =>
        useListKeyboardNavigation(1, { enabled: true, ids: ["c"] }),
      );

      // 焦点在可见项上按 j → 保持在下标 0（没有下一项）
      expect(press("j", items[2]!)).toBe(true);
      expect(result.current.selectedIndex).toBe(0);

      // 焦点在**隐藏**项上 → 不算在列表里（focusedRowIndex = -1）
      expect(press("x", items[0]!)).toBe(false);
      expect(result.current.selectedIds.size).toBe(0);
    } finally {
      HTMLElement.prototype.checkVisibility = original;
    }
  });
});
