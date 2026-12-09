/** 滚动恢复缓存 key 粒度回归。 */
import { describe, expect, it } from "vitest";

import { scrollKeyFor } from "./scroll-key";

describe("scrollKeyFor", () => {
  it("无 search 时就是 pathname", () => {
    expect(scrollKeyFor("/memories", undefined)).toBe("/memories");
    expect(scrollKeyFor("/memories", {})).toBe("/memories");
  });

  it("page=1 与无 page 等价（同一页内容，不该开两个槽）", () => {
    expect(scrollKeyFor("/memories", { page: "1" })).toBe("/memories");
    expect(scrollKeyFor("/memories", { page: 1 })).toBe("/memories");
  });

  it("page>1 独立成槽（否则跨页串槽：第 2 页的滚动位置会套到第 1 页）", () => {
    expect(scrollKeyFor("/memories", { page: "2" })).toBe("/memories?page=2");
    expect(scrollKeyFor("/memories", { page: 7 })).toBe("/memories?page=7");
    expect(scrollKeyFor("/memories", { page: "2" })).not.toBe(
      scrollKeyFor("/memories", { page: "1" }),
    );
  });

  it("筛选文本不参与 key（同一页内容的不同切片，滚动位置应共享）", () => {
    expect(scrollKeyFor("/memories", { user_id: "u_1" })).toBe("/memories");
    expect(scrollKeyFor("/memories", { status: "ACTIVE" })).toBe("/memories");
    expect(scrollKeyFor("/memories", { user_id: "u_1", status: "ACTIVE" })).toBe("/memories");
  });

  it("筛选 + 分页同时存在时只有 page 参与", () => {
    expect(scrollKeyFor("/memories", { user_id: "u_1", page: "3" })).toBe("/memories?page=3");
  });

  it("不同 pathname 互不干扰", () => {
    expect(scrollKeyFor("/tasks", { page: "2" })).toBe("/tasks?page=2");
    expect(scrollKeyFor("/audit", { page: "2" })).toBe("/audit?page=2");
  });

  it("page 为 null / undefined 时回落 pathname（不产生 '?page=undefined'）", () => {
    expect(scrollKeyFor("/memories", { page: null })).toBe("/memories");
    expect(scrollKeyFor("/memories", { page: undefined })).toBe("/memories");
  });
});
