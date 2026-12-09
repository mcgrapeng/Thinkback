/** 滚动锚定判定（C4）回归。 */
import { describe, expect, it } from "vitest";

import {
  scrollBehaviorFor,
  scrollTriggerFor,
  type ListState,
} from "./scroll-anchor";

const base: ListState = { userId: "", scope: "", status: "ALL", page: 1 };

describe("scrollBehaviorFor", () => {
  it("reduced-motion 下用 auto（不要不受控的平滑滚动）", () => {
    expect(scrollBehaviorFor(true)).toBe("auto");
  });

  it("正常模式用 smooth", () => {
    expect(scrollBehaviorFor(false)).toBe("smooth");
  });
});

describe("scrollTriggerFor", () => {
  it("首次渲染不滚（否则进页面就被拽走）", () => {
    expect(scrollTriggerFor(null, base)).toBeNull();
  });

  it("分页变化 → 滚", () => {
    expect(scrollTriggerFor(base, { ...base, page: 2 })).toBe("page");
    expect(scrollTriggerFor({ ...base, page: 3 }, { ...base, page: 2 })).toBe("page");
  });

  it("状态 chip 变化 → 滚", () => {
    expect(scrollTriggerFor(base, { ...base, status: "ACTIVE" })).toBe("status");
  });

  it("筛选框打字 → 不滚（旧实现会滚，打字时页面自己跑掉）", () => {
    expect(scrollTriggerFor(base, { ...base, userId: "u_1" })).toBeNull();
    expect(scrollTriggerFor(base, { ...base, scope: "scope_a" })).toBeNull();
    expect(
      scrollTriggerFor(base, { ...base, userId: "u_1", scope: "scope_a" }),
    ).toBeNull();
  });

  it("完全无变化 → 不滚", () => {
    expect(scrollTriggerFor(base, { ...base })).toBeNull();
  });

  it("打字 + 分页同时变 → 按分页滚（分页优先）", () => {
    expect(
      scrollTriggerFor(base, { ...base, userId: "u_1", page: 2 }),
    ).toBe("page");
  });

  it("状态变化优先于筛选文本变化", () => {
    expect(
      scrollTriggerFor(base, { ...base, userId: "u_1", status: "ACTIVE" }),
    ).toBe("status");
  });

  it("数据刷新但筛选未变 → 不滚（30s 轮询不该拽动页面）", () => {
    expect(scrollTriggerFor(base, { ...base })).toBeNull();
  });

  it("筛选框变化后再点分页 → 仍然滚（分页意图不被筛选吞掉）", () => {
    const afterTyping = { ...base, userId: "u_1" };
    expect(scrollTriggerFor(afterTyping, { ...afterTyping, page: 2 })).toBe("page");
  });
});
