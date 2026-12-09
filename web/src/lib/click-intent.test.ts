/** 点击意图判定回归：拖选文字 / 右键 / 修饰键点击都不该打开详情抽屉。
 *
 * 实测：在记忆行内拖选一段文字 → selection 有内容且 drawer 打开（抽屉盖住刚选的
 * 文本，复制不了）。
 */
import { describe, expect, it } from "vitest";

import { isPlainClick, shouldOpenOnClick } from "./click-intent";

describe("isPlainClick", () => {
  it("主键无修饰 → true", () => {
    expect(isPlainClick({ button: 0 })).toBe(true);
  });

  it("button 缺省视为 0（合成事件 / 测试里的 MouseEvent 可能不带）", () => {
    expect(isPlainClick({})).toBe(true);
  });

  it("右键 / 中键 → false", () => {
    expect(isPlainClick({ button: 1 })).toBe(false);
    expect(isPlainClick({ button: 2 })).toBe(false);
  });

  it("⌘ / Ctrl / Shift / Alt 点击 → false（留给浏览器的新标签页 / 选区扩展）", () => {
    expect(isPlainClick({ metaKey: true })).toBe(false);
    expect(isPlainClick({ ctrlKey: true })).toBe(false);
    expect(isPlainClick({ shiftKey: true })).toBe(false);
    expect(isPlainClick({ altKey: true })).toBe(false);
  });
});

describe("shouldOpenOnClick", () => {
  it("没有选区 + 主键 → 打开", () => {
    window.getSelection()?.removeAllRanges();
    expect(shouldOpenOnClick({ button: 0 })).toBe(true);
  });

  it("有非空选区 → 不打开（拖选文字不是「打开这一行」）", () => {
    const range = document.createRange();
    const node = document.createTextNode("用户偏好使用极简暗色主题");
    document.body.appendChild(node);
    range.selectNodeContents(node);
    const selection = window.getSelection();
    selection?.removeAllRanges();
    selection?.addRange(range);
    expect(selection?.toString()).not.toBe("");
    expect(shouldOpenOnClick({ button: 0 })).toBe(false);
    selection?.removeAllRanges();
    node.remove();
  });

  it("右键即使没有选区也不打开", () => {
    window.getSelection()?.removeAllRanges();
    expect(shouldOpenOnClick({ button: 2 })).toBe(false);
  });

  it("清空选区后恢复可打开", () => {
    const range = document.createRange();
    const node = document.createTextNode("x");
    document.body.appendChild(node);
    range.selectNodeContents(node);
    const selection = window.getSelection();
    selection?.removeAllRanges();
    selection?.addRange(range);
    expect(shouldOpenOnClick({ button: 0 })).toBe(false);
    selection?.removeAllRanges();
    expect(shouldOpenOnClick({ button: 0 })).toBe(true);
    node.remove();
  });
});
