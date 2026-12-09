/** 响应形状守卫（A7）回归。
 *
 * 实测：7 种缺字段响应全部在渲染期抛 TypeError（"Cannot read properties of
 * undefined (reading 'max_pending_tasks')" 等），被路由级 CatchBoundary 吃掉整个
 * 外壳 —— 侧栏 / 顶栏 / skip link 一起消失，root 只剩 2 个节点，且没有重试按钮。
 *
 * 守卫把「渲染期炸」提前成「query 进 error 态」，页面自己的 EmptyState（带重试）
 * 接住，外壳完好。
 */
import { describe, expect, it } from "vitest";

import {
  ApiShapeError,
  expectArray,
  expectKeys,
  expectNested,
  expectNestedArray,
  expectObject,
} from "./guards";

describe("expectObject", () => {
  it("对象通过", () => {
    expect(expectObject({ a: 1 }, "x")).toEqual({ a: 1 });
  });

  it("数组 / null / 原始值都报出字段名", () => {
    for (const bad of [[], null, undefined, 1, "s", true]) {
      expect(() => expectObject(bad, "overview"), String(bad)).toThrow(ApiShapeError);
    }
  });

  it("错误信息含字段名（便于定位）", () => {
    expect(() => expectObject(null, "overview")).toThrow(/overview/);
  });
});

describe("expectArray", () => {
  it("数组通过", () => {
    expect(expectArray([1, 2], "tasks")).toEqual([1, 2]);
  });

  it("非数组报错（tasks 非数组是实测过的真实漂移）", () => {
    expect(() => expectArray({ items: [] }, "tasks")).toThrow(/tasks.*数组/);
  });
});

describe("expectKeys", () => {
  it("全部存在则通过", () => {
    expect(() => expectKeys({ a: 1, b: 2 }, ["a", "b"], "x")).not.toThrow();
  });

  it("缺哪个字段就在错误里点名", () => {
    expect(() => expectKeys({ a: 1 }, ["a", "b", "c"], "row")).toThrow(/b, c/);
  });

  it("值为 undefined 但键存在 → 通过（键存在才算契约的一部分）", () => {
    expect(() => expectKeys({ a: undefined }, ["a"], "x")).not.toThrow();
  });

  it("值为 null 但键存在 → 通过（null 是合法值）", () => {
    expect(() => expectKeys({ a: null }, ["a"], "x")).not.toThrow();
  });
});

describe("expectNested", () => {
  it("嵌套对象通过并返回它", () => {
    expect(expectNested({ l3: { workers: 8 } }, "l3", "overview")).toEqual({ workers: 8 });
  });

  it("缺失 / 非对象报错", () => {
    expect(() => expectNested({}, "l3", "overview")).toThrow(/overview\.l3/);
    expect(() => expectNested({ l3: [] }, "l3", "overview")).toThrow(/overview\.l3/);
    expect(() => expectNested({ l3: null }, "l3", "overview")).toThrow(/overview\.l3/);
  });
});

describe("expectNestedArray", () => {
  it("嵌套数组通过并返回它", () => {
    expect(expectNestedArray({ items: [1] }, "items", "memories")).toEqual([1]);
  });

  it("缺失 / 非数组报错（memories 缺 items 是实测过的真实漂移）", () => {
    expect(() => expectNestedArray({ total: 0 }, "items", "memories")).toThrow(/memories\.items/);
    expect(() => expectNestedArray({ items: {} }, "items", "memories")).toThrow(/memories\.items/);
  });

  it("空数组合法", () => {
    expect(expectNestedArray({ items: [] }, "items", "memories")).toEqual([]);
  });
});

describe("ApiShapeError", () => {
  it("是 Error 的子类且有名字", () => {
    const err = new ApiShapeError("x");
    expect(err).toBeInstanceOf(Error);
    expect(err.name).toBe("ApiShapeError");
  });

  it("消息带中文前缀（用户可读）", () => {
    expect(new ApiShapeError("缺 l3").message).toContain("响应格式与预期不符");
  });
});
