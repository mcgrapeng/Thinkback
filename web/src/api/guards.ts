/** 响应形状守卫：后端 shape 漂移时给出可读错误，而不是在渲染期炸成
 *  "Cannot read properties of undefined (reading 'xxx')"。
 *
 * 实测背景：7 种缺字段响应（overview 缺 l3 / throughput、memories 缺 items、
 * tasks 非数组、audit 缺 detail、config 缺 fields、health 缺 flags）全部在
 * 渲染期抛 TypeError，被路由级 CatchBoundary 吃掉整个外壳。
 *
 * 两层防御：
 *   1. queryFn 里过守卫 —— 形状不对就让 query 进 error 态，页面自己的
 *      EmptyState（带重试）接住，外壳完好；
 *   2. 渲染期仍抛错 —— `defaultErrorComponent`（lib/route-error.tsx）接住，
 *      同样保留导航。
 */

import i18n from "@/lib/i18n";

/** 响应形状与预期不符。`detail` 指出缺的是哪个字段。 */
export class ApiShapeError extends Error {
  constructor(detail: string) {
    super(i18n.t("响应格式与预期不符：{{detail}}", { detail }));
    this.name = "ApiShapeError";
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** 断言顶层是对象。 */
export function expectObject(value: unknown, what: string): Record<string, unknown> {
  if (!isRecord(value)) throw new ApiShapeError(i18n.t("{{what}} 应为对象", { what }));
  return value;
}

/** 断言顶层是数组。 */
export function expectArray(value: unknown, what: string): unknown[] {
  if (!Array.isArray(value)) throw new ApiShapeError(i18n.t("{{what}} 应为数组", { what }));
  return value;
}

/** 断言对象上有这些键（值可以是 undefined 之外的一切；缺失才报错）。 */
export function expectKeys(
  value: Record<string, unknown>,
  keys: readonly string[],
  what: string,
): void {
  const missing = keys.filter((key) => !(key in value));
  if (missing.length > 0) {
    throw new ApiShapeError(
      i18n.t("{{what}} 缺少字段 {{missing}}", { what, missing: missing.join(", ") }),
    );
  }
}

/** 断言某键是对象（允许空对象，不允许缺失 / 非对象）。 */
export function expectNested(
  value: Record<string, unknown>,
  key: string,
  what: string,
): Record<string, unknown> {
  const nested = value[key];
  if (!isRecord(nested))
    throw new ApiShapeError(i18n.t("{{what}}.{{key}} 应为对象", { what, key }));
  return nested;
}

/** 断言某键是数组。 */
export function expectNestedArray(
  value: Record<string, unknown>,
  key: string,
  what: string,
): unknown[] {
  const nested = value[key];
  if (!Array.isArray(nested))
    throw new ApiShapeError(i18n.t("{{what}}.{{key}} 应为数组", { what, key }));
  return nested;
}
