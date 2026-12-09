/** POP 滚动恢复纯函数回归。 */
import { describe, expect, it, vi } from "vitest";

import {
  MAX_RESTORE_ATTEMPTS,
  readScrollCache,
  targetScrollFor,
  tryRestore,
  writeScrollCache,
  type ScrollCache,
} from "./pop-scroll-restore";

/** 假的 Storage：只需要 length / key / getItem。 */
function fakeStorage(entries: Record<string, string>): Storage {
  const keys = Object.keys(entries);
  return {
    get length() {
      return keys.length;
    },
    key: (i: number) => keys[i] ?? null,
    getItem: (k: string) => entries[k] ?? null,
  } as unknown as Storage;
}

const CACHE_KEY = "tsr-scroll-restoration-v1_3";

describe("readScrollCache", () => {
  it("读到 router 写入的缓存", () => {
    const storage = fakeStorage({
      [CACHE_KEY]: JSON.stringify({ "/memories": { window: { scrollX: 0, scrollY: 1200 } } }),
    });
    expect(readScrollCache(storage)).toEqual({
      "/memories": { window: { scrollX: 0, scrollY: 1200 } },
    });
  });

  it("key 带版本后缀也能命中（按 marker 匹配，不硬编码整串）", () => {
    const storage = fakeStorage({
      "tsr-scroll-restoration-v9_99": JSON.stringify({ "/": { window: { scrollX: 0, scrollY: 5 } } }),
    });
    expect(readScrollCache(storage)["/"]).toEqual({ window: { scrollX: 0, scrollY: 5 } });
  });

  it("storage 为 null 时返回空对象（隐私模式下不可用）", () => {
    expect(readScrollCache(null)).toEqual({});
  });

  it("JSON 损坏时静默降级，不抛错", () => {
    const storage = fakeStorage({ [CACHE_KEY]: "{not json" });
    expect(() => readScrollCache(storage)).not.toThrow();
    expect(readScrollCache(storage)).toEqual({});
  });

  it("值为数组 / 原始值时返回空对象（形状不对不算缓存）", () => {
    expect(readScrollCache(fakeStorage({ [CACHE_KEY]: "[1,2]" }))).toEqual({});
    expect(readScrollCache(fakeStorage({ [CACHE_KEY]: '"str"' }))).toEqual({});
    expect(readScrollCache(fakeStorage({ [CACHE_KEY]: "null" }))).toEqual({});
  });

  it("没有相关 key 时返回空对象", () => {
    expect(readScrollCache(fakeStorage({ other: "{}" }))).toEqual({});
  });

  it("getItem 抛错（配额满）时静默降级", () => {
    const storage = {
      get length() {
        return 1;
      },
      key: () => CACHE_KEY,
      getItem: () => {
        throw new Error("QuotaExceededError");
      },
    } as unknown as Storage;
    expect(() => readScrollCache(storage)).not.toThrow();
    expect(readScrollCache(storage)).toEqual({});
  });
});

/** 可写的假 Storage：支持 setItem。 */
function writableStorage(initial: Record<string, string> = {}): Storage {
  const data = { ...initial };
  return {
    get length() {
      return Object.keys(data).length;
    },
    key: (i: number) => Object.keys(data)[i] ?? null,
    getItem: (k: string) => data[k] ?? null,
    setItem: (k: string, v: string) => {
      data[k] = v;
    },
  } as unknown as Storage;
}

describe("writeScrollCache", () => {
  it("写入后能读回", () => {
    const storage = writableStorage();
    writeScrollCache(storage, "/memories", { scrollX: 0, scrollY: 1200 });
    expect(targetScrollFor(readScrollCache(storage), "/memories")).toEqual({
      scrollX: 0,
      scrollY: 1200,
    });
  });

  it("不同 key 互不覆盖", () => {
    const storage = writableStorage();
    writeScrollCache(storage, "/memories", { scrollX: 0, scrollY: 1200 });
    writeScrollCache(storage, "/tasks", { scrollX: 0, scrollY: 300 });
    const cache = readScrollCache(storage);
    expect(targetScrollFor(cache, "/memories")).toEqual({ scrollX: 0, scrollY: 1200 });
    expect(targetScrollFor(cache, "/tasks")).toEqual({ scrollX: 0, scrollY: 300 });
  });

  it("同 key 重复写以最后一次为准", () => {
    const storage = writableStorage();
    writeScrollCache(storage, "/memories", { scrollX: 0, scrollY: 100 });
    writeScrollCache(storage, "/memories", { scrollX: 0, scrollY: 900 });
    expect(targetScrollFor(readScrollCache(storage), "/memories")?.scrollY).toBe(900);
  });

  it("与 router 已写的缓存共存（不丢它的条目）", () => {
    const storage = writableStorage({
      "tsr-scroll-restoration-v1_3": JSON.stringify({ "/": { window: { scrollX: 0, scrollY: 5 } } }),
    });
    writeScrollCache(storage, "/memories", { scrollX: 0, scrollY: 1200 });
    const cache = readScrollCache(storage);
    expect(targetScrollFor(cache, "/")).toEqual({ scrollX: 0, scrollY: 5 });
    expect(targetScrollFor(cache, "/memories")).toEqual({ scrollX: 0, scrollY: 1200 });
  });

  it("storage 为 null 时不抛错", () => {
    expect(() => writeScrollCache(null, "/x", { scrollX: 0, scrollY: 1 })).not.toThrow();
  });

  it("setItem 抛错（配额满）时静默降级", () => {
    const storage = {
      get length() {
        return 0;
      },
      key: () => null,
      getItem: () => null,
      setItem: () => {
        throw new Error("QuotaExceededError");
      },
    } as unknown as Storage;
    expect(() => writeScrollCache(storage, "/x", { scrollX: 0, scrollY: 1 })).not.toThrow();
  });
});

describe("targetScrollFor", () => {
  const cache: ScrollCache = { "/memories": { window: { scrollX: 0, scrollY: 1200 } } };

  it("命中时返回目标位置", () => {
    expect(targetScrollFor(cache, "/memories")).toEqual({ scrollX: 0, scrollY: 1200 });
  });

  it("key 不存在返回 null", () => {
    expect(targetScrollFor(cache, "/tasks")).toBeNull();
  });

  it("条目缺 window 字段返回 null（元素级缓存不参与）", () => {
    expect(targetScrollFor({ "/x": {} } as ScrollCache, "/x")).toBeNull();
  });

  it("非有限数值返回 null（脏数据不能传给 scrollTo）", () => {
    expect(
      targetScrollFor({ "/x": { window: { scrollX: NaN, scrollY: 0 } } } as ScrollCache, "/x"),
    ).toBeNull();
    expect(
      targetScrollFor(
        { "/x": { window: { scrollX: 0, scrollY: Infinity } } } as ScrollCache,
        "/x",
      ),
    ).toBeNull();
  });
});

describe("tryRestore", () => {
  it("无缓存时视为完成（不重试、不滚动）", () => {
    const scrollTo = vi.fn();
    expect(tryRestore(null, scrollTo, 5000)).toBe(true);
    expect(scrollTo).not.toHaveBeenCalled();
  });

  it("内容够高时立即恢复，用 instant（后退不该有动效）", () => {
    const scrollTo = vi.fn();
    expect(tryRestore({ scrollX: 0, scrollY: 1200 }, scrollTo, 5000)).toBe(true);
    expect(scrollTo).toHaveBeenCalledWith({ top: 1200, left: 0, behavior: "instant" });
  });

  it("内容还不够高时返回 false（让调用方重试）", () => {
    const scrollTo = vi.fn();
    expect(tryRestore({ scrollX: 0, scrollY: 1200 }, scrollTo, 300)).toBe(false);
    expect(scrollTo).not.toHaveBeenCalled();
  });

  it("目标恰等于可滚动上限时恢复（边界不算不够高）", () => {
    const scrollTo = vi.fn();
    expect(tryRestore({ scrollX: 0, scrollY: 1200 }, scrollTo, 1200)).toBe(true);
    expect(scrollTo).toHaveBeenCalledTimes(1);
  });

  it("重试上限是有限次数（不会无限等待内容）", () => {
    expect(MAX_RESTORE_ATTEMPTS).toBeGreaterThan(0);
    expect(MAX_RESTORE_ATTEMPTS).toBeLessThanOrEqual(10);
  });
});
