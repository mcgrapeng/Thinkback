/** URL search 参数校验（B3）回归。
 *
 * 旧实现 6 个路由全无 validateSearch，useSearch 的返回值被 `as { ... }` 硬断言：
 *   - `?page=0` → 发出 `offset=-50`（后端 422，被 React Query 吞掉重试）
 *   - `?status=BOGUS` → 发出 `statuses=BOGUS`（后端 400）
 *   - `?tab=<script>` 之类直接进 UI 渲染
 *
 * 修法：纯函数把不可信字符串收敛成合法值，越界/非法一律回落默认，不抛错。
 */
import { describe, expect, it } from "vitest";

import { parsePage, parseStatus, parseTab, parseString } from "./search-params";

describe("parsePage", () => {
  it("合法正整数原样返回", () => {
    expect(parsePage("3")).toBe(3);
    expect(parsePage(3)).toBe(3);
  });

  it("缺省回落 1", () => {
    expect(parsePage(undefined)).toBe(1);
    expect(parsePage(null)).toBe(1);
    expect(parsePage("")).toBe(1);
  });

  it("page=0 回落 1（旧实现会算出 offset=-50）", () => {
    expect(parsePage("0")).toBe(1);
    expect(parsePage(0)).toBe(1);
  });

  it("负数与小数回落 1", () => {
    expect(parsePage("-2")).toBe(1);
    expect(parsePage("1.9")).toBe(1);
  });

  it("非数字回落 1", () => {
    expect(parsePage("abc")).toBe(1);
    expect(parsePage(NaN)).toBe(1);
  });

  it("超大页码夹到上限（避免 offset 溢出后端 limit 上限）", () => {
    expect(parsePage("999999999")).toBeLessThanOrEqual(10_000);
  });

  it("永不返回小于 1 的值（offset 不为负）", () => {
    for (const raw of ["0", "-1", "abc", "", null, undefined, "1e9", "-0"]) {
      expect(parsePage(raw as never)).toBeGreaterThanOrEqual(1);
    }
  });
});

describe("parseStatus", () => {
  const allowed = ["ALL", "ACTIVE", "SUPERSEDED", "DELETED", "SUPPRESSED"] as const;

  it("白名单内原样返回", () => {
    for (const value of allowed) {
      expect(parseStatus(value, allowed, "ALL")).toBe(value);
    }
  });

  it("非法值回落默认（旧实现会把 BOGUS 发给后端）", () => {
    expect(parseStatus("BOGUS", allowed, "ALL")).toBe("ALL");
    expect(parseStatus("<script>", allowed, "ALL")).toBe("ALL");
    expect(parseStatus("active", allowed, "ALL")).toBe("ALL"); // 大小写敏感，不猜
  });

  it("缺省回落默认", () => {
    expect(parseStatus(undefined, allowed, "ALL")).toBe("ALL");
    expect(parseStatus(null, allowed, "ALL")).toBe("ALL");
  });

  it("返回值的类型收窄在白名单内", () => {
    expect(allowed).toContain(parseStatus("BOGUS", allowed, "ALL"));
  });
});

describe("parseTab", () => {
  const tabs = ["all", "running", "failed", "dead_letter"] as const;

  it("白名单内原样返回", () => {
    expect(parseTab("failed", tabs, "all")).toBe("failed");
  });

  it("非法值回落默认", () => {
    expect(parseTab("nope", tabs, "all")).toBe("all");
  });
});

describe("parseString", () => {
  it("字符串原样返回", () => {
    expect(parseString("u_8421")).toBe("u_8421");
  });

  it("空白修剪成空串", () => {
    expect(parseString("  u_1  ")).toBe("u_1");
    expect(parseString("   ")).toBe("");
  });

  it("非字符串回落空串", () => {
    expect(parseString(undefined)).toBe("");
    expect(parseString(null)).toBe("");
    expect(parseString(42 as never)).toBe("");
    expect(parseString({} as never)).toBe("");
  });

  it("超长截断（防止把整段 payload 塞进查询串）", () => {
    const long = "x".repeat(500);
    expect(parseString(long).length).toBeLessThanOrEqual(128);
  });
});
