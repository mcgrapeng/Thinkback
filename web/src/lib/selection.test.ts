/** 选择集标识（A3/A4）回归。
 *
 * 旧实现用**行下标字符串**（String(i)）当选择集 key：
 *   - 选中第 1 页的 row0/row1 → 翻页 → 底部条仍显示「2 条已选」→ 点「对比」
 *     实际比对的是第 2 页的 row0/row1 —— 人工核验看到的是另外两条记忆，无任何警告。
 *   - totalItems 硬编码 50：只有 3 行数据时点「全选」→ 显示「50 条已选」。
 *
 * 修法：选择集改存稳定 ID（memory_id），并在数据变更后剔除已不存在的 ID。
 */
import { describe, expect, it } from "vitest";

import { pruneSelection, selectionCount } from "./selection";

describe("pruneSelection（A3）", () => {
  it("剔除已不在当前页的选择 ID", () => {
    const prev = new Set(["m1", "m2"]);
    const next = pruneSelection(prev, ["m3", "m4"]);
    expect([...next]).toEqual([]);
  });

  it("保留仍在当前页的选择 ID", () => {
    const prev = new Set(["m1", "m2"]);
    const next = pruneSelection(prev, ["m2", "m3"]);
    expect([...next]).toEqual(["m2"]);
  });

  it("原集合不被修改（纯函数）", () => {
    const prev = new Set(["m1", "m2"]);
    pruneSelection(prev, ["m3"]);
    expect([...prev]).toEqual(["m1", "m2"]);
  });

  it("空选择集保持空", () => {
    expect(pruneSelection(new Set(), ["m1"]).size).toBe(0);
  });

  it("当前页为空时清空全部选择", () => {
    expect(pruneSelection(new Set(["m1", "m2"]), []).size).toBe(0);
  });

  it("跨页选择不再发生：第 1 页 ID 与第 2 页 ID 不相交 → 翻页后必为空", () => {
    const page1 = ["m0", "m1", "m2"];
    const page2 = ["m50", "m51", "m52"];
    const selected = new Set([page1[0]!, page1[1]!]);
    expect(pruneSelection(selected, page2).size).toBe(0);
  });
});

describe("selectionCount（A4）", () => {
  it("计数取实际行数，不是硬编码页大小", () => {
    expect(selectionCount(3)).toBe(3);
    expect(selectionCount(0)).toBe(0);
    expect(selectionCount(50)).toBe(50);
  });

  it("3 行数据时全选得到 3，不是 50", () => {
    const ids = ["a", "b", "c"];
    expect(selectionCount(ids.length)).toBe(3);
    expect(selectionCount(ids.length)).not.toBe(50);
  });

  it("负数输入夹到 0（防御 page 越界）", () => {
    expect(selectionCount(-1)).toBe(0);
  });
});
