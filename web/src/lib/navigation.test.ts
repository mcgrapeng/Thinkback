/** 导航助手回归：View Transition 只给「换页面」，同页改 search 不给。
 *
 * 这个模块之前**没有测试**，于是前端变异审计里它是唯一 0% 覆盖的文件
 * （29 个变异体全部 no-coverage）—— 门禁对它完全失明。
 *
 * 判据用 pathname（与 main.tsx 的焦点移动同一口径）：pathname 变了才是
 * 换页面；同页改筛选（`navigate({ search, replace: true })`）不该触发
 * 整页 root 快照 cross-fade。
 */
import { describe, expect, it } from "vitest";

import { isPathChange, linkToOf, linkViewTransition } from "./navigation";

describe("isPathChange", () => {
  it("换页面算路径变化", () => {
    expect(isPathChange("/tasks", "/memories")).toBe(true);
  });

  it("同页同路径不算变化", () => {
    expect(isPathChange("/tasks", "/tasks")).toBe(false);
  });

  it("同页只改 search 不算变化（这是本模块存在的原因）", () => {
    expect(isPathChange("/tasks", "/tasks?tab=failed")).toBe(false);
  });

  it("只改 hash 不算变化", () => {
    expect(isPathChange("/tasks", "/tasks#row-3")).toBe(false);
  });

  it("search 在前 hash 在后都能剥掉", () => {
    expect(isPathChange("/tasks", "/tasks?tab=failed#row-3")).toBe(false);
  });

  it("目标缺省时不算变化（没给目标就别开过渡）", () => {
    expect(isPathChange("/tasks", undefined)).toBe(false);
  });

  it("目标为空字符串时算根路径", () => {
    // "" 剥掉 query/hash 后是空串 → 兜底成 "/" → 与 "/" 比。
    expect(isPathChange("/", "")).toBe(false);
    expect(isPathChange("/tasks", "")).toBe(true);
  });

  it("对象目标优先取 pathname", () => {
    expect(isPathChange("/tasks", { pathname: "/tasks" })).toBe(false);
    expect(isPathChange("/tasks", { pathname: "/memories" })).toBe(true);
  });

  it("对象目标没有 pathname 时退回 to", () => {
    expect(isPathChange("/tasks", { to: "/tasks" })).toBe(false);
    expect(isPathChange("/tasks", { to: "/memories" })).toBe(true);
  });

  it("pathname 优先于 to（两者冲突时以 pathname 为准）", () => {
    expect(isPathChange("/tasks", { pathname: "/tasks", to: "/memories" })).toBe(false);
    expect(isPathChange("/tasks", { pathname: "/memories", to: "/tasks" })).toBe(true);
  });

  it("对象目标两个字段都缺时不算变化", () => {
    expect(isPathChange("/tasks", {})).toBe(false);
  });
});

describe("linkViewTransition", () => {
  it("换页面才开过渡", () => {
    expect(linkViewTransition("/tasks", "/memories")).toBe(true);
  });

  it("同页改筛选不开过渡", () => {
    expect(linkViewTransition("/tasks", "/tasks?tab=failed")).toBe(false);
  });
});

describe("linkToOf", () => {
  it("字符串目标原样取出", () => {
    // TanStack 的 to 是路由字面量联合类型，这里用仓里真实存在的路由。
    expect(linkToOf({ to: "/tasks" })).toBe("/tasks");
  });

  it("非字符串目标取不到", () => {
    // TanStack 的 to 可以是对象；这里只承诺字符串路径。
    expect(linkToOf({ to: undefined })).toBeUndefined();
  });
});
