/** useCountUp 的动效契约（F16）回归。
 *
 * F16：旧实现的时长硬编码 `duration = 700`，违反 DESIGN.md §6
 * 「全部 animation / transition 简写都引用 token，不写毫秒字面量」。
 * 现在时长读 CSS token `--duration-editorial`，读不到才回落到默认值。
 *
 * 同时钉住两个不该回归的行为：
 *   - prefers-reduced-motion 下立即跳到 target（不缓动）
 *   - 动画中途改 target 时从**当前显示值**起步，不回退
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useCountUp } from "./use-count-up";

/** 把 requestAnimationFrame 变成可手动推进的假时钟。
 *
 * jsdom 不实现 requestAnimationFrame（浏览器有），所以用 stubGlobal 而不是 spyOn。
 */
function mockRaf() {
  let now = 0;
  const callbacks = new Map<number, FrameRequestCallback>();
  let nextId = 1;
  vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => {
    const id = nextId++;
    callbacks.set(id, cb);
    return id;
  });
  vi.stubGlobal("cancelAnimationFrame", (id: number) => {
    callbacks.delete(id);
  });
  // performance.now() 必须与 rAF 回调的时间戳同源 —— useCountUp 用它取起点，
  // 用 rAF 回调的 now 算进度。两个时钟基准不同时，算出的 elapsed 是负数。
  vi.stubGlobal("performance", { now: () => now });
  return {
    /** 推进 n 帧，每帧 16ms。 */
    advance(frames: number, msPerFrame = 16) {
      for (let i = 0; i < frames; i++) {
        now += msPerFrame;
        const pending = [...callbacks.values()];
        callbacks.clear();
        for (const cb of pending) cb(now);
      }
    },
  };
}

function setReducedMotion(on: boolean) {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: on && query.includes("prefers-reduced-motion"),
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  }));
}

/** 在根元素上放一个 --duration-editorial。 */
function setDurationToken(value: string) {
  document.documentElement.style.setProperty("--duration-editorial", value);
}

afterEach(() => {
  document.documentElement.style.removeProperty("--duration-editorial");
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("useCountUp 时长走 CSS token（F16）", () => {
  it("源码里没有硬编码的毫秒字面量默认值", async () => {
    const { readFileSync } = await import("node:fs");
    const path = await import("node:path");
    const source = readFileSync(path.resolve(process.cwd(), "src/lib/use-count-up.ts"), "utf8");
    // 剥注释：注释里会复述旧写法（`duration = 700`），那不是代码里还有。
    const code = source.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/[^\n]*/g, "");
    expect(code).not.toMatch(/duration\s*=\s*\d+/);
    expect(code).toContain("--duration-editorial");
  });

  it("token 是 320ms 时动画按 320ms 走完", () => {
    setReducedMotion(false);
    setDurationToken("320ms");
    const raf = mockRaf();
    const { result, rerender } = renderHook(({ t }) => useCountUp(t), {
      initialProps: { t: 0 },
    });
    act(() => raf.advance(1));
    rerender({ t: 1000 });
    act(() => raf.advance(1));
    // 推进 320ms 以上应到达终点
    act(() => raf.advance(30));
    expect(result.current).toBe(1000);
  });

  it("token 读不到时回落到默认值（不 NaN、不卡死）", () => {
    setReducedMotion(false);
    // 不设 token —— jsdom 里 getComputedStyle 拿不到自定义属性的值
    const raf = mockRaf();
    const { result, rerender } = renderHook(({ t }) => useCountUp(t), {
      initialProps: { t: 0 },
    });
    act(() => raf.advance(1));
    rerender({ t: 500 });
    act(() => raf.advance(60));
    expect(result.current).toBe(500);
  });

  it("token 用秒单位也能解析", () => {
    setReducedMotion(false);
    setDurationToken("0.2s");
    const raf = mockRaf();
    const { result, rerender } = renderHook(({ t }) => useCountUp(t), {
      initialProps: { t: 0 },
    });
    act(() => raf.advance(1));
    rerender({ t: 300 });
    act(() => raf.advance(20));
    expect(result.current).toBe(300);
  });
});

describe("useCountUp 的既有契约不回归", () => {
  it("prefers-reduced-motion 下立即跳到 target", () => {
    setReducedMotion(true);
    mockRaf();
    const { result, rerender } = renderHook(({ t }) => useCountUp(t), {
      initialProps: { t: 0 },
    });
    rerender({ t: 999 });
    expect(result.current).toBe(999);
  });

  it("动画中途改 target 从当前显示值起步（不回退）", () => {
    setReducedMotion(false);
    setDurationToken("1000ms");
    const raf = mockRaf();
    const { result, rerender } = renderHook(({ t }) => useCountUp(t), {
      initialProps: { t: 0 },
    });
    act(() => raf.advance(1));
    rerender({ t: 1000 });
    act(() => raf.advance(10));
    const mid = result.current;
    expect(mid).toBeGreaterThan(0);
    expect(mid).toBeLessThan(1000);
    // 改 target 到 2000：下一帧的值必须 >= mid（不回退）
    rerender({ t: 2000 });
    act(() => raf.advance(1));
    expect(result.current).toBeGreaterThanOrEqual(mid);
  });
});
