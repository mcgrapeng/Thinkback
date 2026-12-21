import { assert, constant, constantFrom, double, integer, pre, property, string } from "fast-check";
import { describe, expect, it } from "vitest";

import { deltaTone, type DeltaPolarity } from "./delta-tone";
import { scrollKeyFor } from "./scroll-key";
import { formatTime } from "./utils";

/**
 * 属性测试：把「对所有输入都该成立的性质」写成断言，用 fast-check 随机生成
 * 输入去找反例。
 *
 * 为什么补这一层：现有的 vitest 用例是**举例式**的 —— 给几个具体输入、
 * 断言具体输出。举例覆盖不到边角（空字符串、极大页码、特殊字符、
 * 浮点边界），而这些恰恰是缺陷聚集处。属性测试用几百个随机输入去撞
 * 同一个性质，能撞出举例子想不到的输入。
 *
 * 性质必须是**真的**性质，不能是把实现抄一遍。这里每条性质都是一句
 * 独立的话，跟实现无关 —— 实现改了但性质还成立，测试就该继续绿；
 * 实现改坏了性质，测试立刻红。
 */
describe("scrollKeyFor 的性质", () => {
  it("缺省 page 与 page=1 得到同一个 key", () => {
    assert(
      property(string(), constant(null), (pathname) => {
        expect(scrollKeyFor(pathname, undefined)).toBe(scrollKeyFor(pathname, { page: 1 }));
        expect(scrollKeyFor(pathname, undefined)).toBe(scrollKeyFor(pathname, { page: "1" }));
      }),
    );
  });

  it("key 一定以 pathname 开头（不会被别的路由串槽）", () => {
    assert(
      property(string(), integer({ min: 2, max: 9999 }), (pathname, page) => {
        expect(scrollKeyFor(pathname, { page }).startsWith(pathname)).toBe(true);
      }),
    );
  });

  it("不同的 page 得到不同的 key（同页不同页不串槽）", () => {
    assert(
      property(string(), integer({ min: 2, max: 9999 }), integer({ min: 2, max: 9999 }), (pathname, a, b) => {
        pre(a !== b);
        expect(scrollKeyFor(pathname, { page: a })).not.toBe(scrollKeyFor(pathname, { page: b }));
      }),
    );
  });

  it("与 page 无关的 search 维度不参与 key", () => {
    assert(
      property(string(), string(), (pathname, filter) => {
        expect(scrollKeyFor(pathname, { filter })).toBe(scrollKeyFor(pathname, {}));
      }),
    );
  });
});

describe("deltaTone 的性质", () => {
  it("delta 为 0 一律 neutral（不看极性）", () => {
    assert(
      property(constantFrom<DeltaPolarity>("higher-better", "lower-better", "neutral"), (polarity) => {
        expect(deltaTone(0, polarity)).toBe("neutral");
      }),
    );
  });

  it("极性为 neutral 时一律 neutral", () => {
    assert(
      property(double({ noNaN: true, noDefaultInfinity: true }), (delta) => {
        expect(deltaTone(delta, "neutral")).toBe("neutral");
      }),
    );
  });

  it("符号翻转 → positive/negative 对调（极性决定哪个是哪个）", () => {
    assert(
      property(
        double({ min: 0.0001, max: 1000, noNaN: true }),
        constantFrom<DeltaPolarity>("higher-better", "lower-better"),
        (magnitude, polarity) => {
          const up = deltaTone(magnitude, polarity);
          const down = deltaTone(-magnitude, polarity);
          // 同一极性下，符号相反必得相反的色调，且都不是 neutral
          expect(up).not.toBe("neutral");
          expect(down).not.toBe("neutral");
          expect(up === "positive").toBe(down === "negative");
        },
      ),
    );
  });

  it("换极性 → 色调对调（同样的增量，好坏相反）", () => {
    assert(
      property(
        double({ min: 0.0001, max: 1000, noNaN: true }),
        (magnitude) => {
          expect(deltaTone(magnitude, "higher-better")).toBe(
            deltaTone(-magnitude, "lower-better"),
          );
        },
      ),
    );
  });

  it("变化越大不改变色调（符号决定一切）", () => {
    assert(
      property(
        double({ min: 0.0001, max: 1000, noNaN: true }),
        constantFrom<DeltaPolarity>("higher-better", "lower-better"),
        (magnitude, polarity) => {
          expect(deltaTone(magnitude * 1000, polarity)).toBe(deltaTone(magnitude, polarity));
        },
      ),
    );
  });
});

describe("formatTime 的性质", () => {
  it("空值一律返回占位符", () => {
    assert(
      property(constantFrom(null, undefined, ""), (value) => {
        expect(formatTime(value)).toBe("—");
      }),
    );
  });

  it("非法时间一律返回占位符，不抛错", () => {
    assert(
      // 只喂**一定非法**的输入：new Date() 能解析的字符串很多（"2000" 就是
      // 合法日期），用任意字符串断言「一律占位符」是错的性质。
      property(
        string().filter((s) => Number.isNaN(new Date(s).getTime())),
        (value) => {
          expect(() => formatTime(value)).not.toThrow();
          expect(formatTime(value)).toBe("—");
        },
      ),
    );
  });

  it("同一个输入总是得到同一个输出（无随机性）", () => {
    assert(
      property(integer({ min: 0, max: 4_102_444_800_000 }), (epochMs) => {
        expect(formatTime(epochMs)).toBe(formatTime(epochMs));
      }),
    );
  });

  it("Date 与同值毫秒数结果一致", () => {
    assert(
      property(integer({ min: 0, max: 4_102_444_800_000 }), (epochMs) => {
        expect(formatTime(new Date(epochMs))).toBe(formatTime(epochMs));
      }),
    );
  });
});
