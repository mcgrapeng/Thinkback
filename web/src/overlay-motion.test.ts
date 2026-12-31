/** 弹层出场动画真的存在（F15）回归。
 *
 * 根因：sheet 面板的动画类用 **Tailwind 变体语法** 挂在自定义类名上：
 *
 *   data-[state=open]:sheet-panel-from-right
 *
 * Tailwind v4 只为「它认识的工具类」生成变体规则。`sheet-panel-from-right` 是
 * index.css 里手写的类，不是 Tailwind 工具类，于是整条变体规则**根本没生成**：
 *
 *   构建产物里有 .sheet-panel-from-right{animation:panel-in-right ...}
 *   但没有 [data-state=open].sheet-panel-from-right{...}
 *
 * 实测（Playwright，mock dev server，抽屉打开后读 computed style）：
 *   .sheet-panel  data-state=open  animation-name=none  duration=0s
 *   .sheet-overlay data-state=open animation-name=overlay-in duration=0.2s
 *
 * 遮罩能出场是因为它走的是**手写 CSS 选择器** `.sheet-overlay[data-state="open"]`，
 * 不经过 Tailwind 变体解析。面板的入场与出场因此都是瞬切（面板直接闪没）。
 *
 * 修法：面板的动画改用与 overlay 同一套手写 CSS 选择器挂载，
 * 不再让 Tailwind 变体去解析自定义类名。
 *
 * 本测试钉住两件事：
 *   1. 源码里不再出现 `data-[state=...]:<自定义类名>` 这种写法
 *   2. index.css 里每个弹层动画类都有对应的 [data-state=...] 选择器
 */
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

function src(rel: string): string {
  return readFileSync(path.resolve(process.cwd(), rel), "utf8");
}

function code(rel: string): string {
  return src(rel)
    .replace(/\/\*[\s\S]*?\*\//g, "")
    // 行注释不假设在行首：className 表达式里的注释（如 `side === "right" &&\n  // 旧写法 …`）
    // 前面有代码，锚在 ^\s* 上会漏掉。
    .replace(/\/\/[^\n]*/g, "");
}

const CSS = code("src/index.css");
const SHEET = code("src/components/ui/sheet.tsx");
const DIALOG = code("src/components/ui/dialog.tsx");
const ALERT_DIALOG = code("src/components/ui/alert-dialog.tsx");

/** 断言失败时只打印结论，不打印整段 CSS。 */
function expectMatch(label: string, source: string, re: RegExp): void {
  expect(re.test(source), `${label} — 期望匹配 ${re}`).toBe(true);
}

/** index.css 里定义的自定义动画类（带 animation 简写的那种）。
 *
 * 只收「index.css 自己写的」类名 —— Tailwind 自带的 animate-* 是框架工具类，
 * 由框架生成变体规则，不需要 data-state 选择器。
 *
 * 匹配范围包括 `.cls { animation: … }` 与 `.cls[data-state=…] { animation: … }`
 * 两种形态（后者是现在的写法：方向由 data-side 决定，类名本身不带状态）。
 */
function customAnimationClasses(css: string): string[] {
  const names = new Set<string>();
  for (const m of css.matchAll(/\.([a-z][\w-]*)\s*(?:\[data-state[^\]]*\])?\s*\{[^}]*animation\s*:/g)) {
    names.add(m[1]!);
  }
  // animate-* 是 Tailwind 内置动画工具类，@theme / @keyframes 派生，不归这里管。
  return [...names].filter((n) => !n.startsWith("animate-"));
}

describe("弹层动画类用 Tailwind 变体语法挂自定义类名（F15）", () => {
  const custom = new Set(customAnimationClasses(CSS));

  it("自定义动画类至少存在（否则本测试是空跑）", () => {
    expect(custom.size, "index.css 里没找到带 animation 的自定义类").toBeGreaterThan(0);
  });

  for (const [name, source] of [
    ["sheet", SHEET],
    ["dialog", DIALOG],
    ["alert-dialog", ALERT_DIALOG],
  ] as const) {
    it(`${name} 不用 data-[state=..]:<自定义动画类> 挂动画`, () => {
      // 匹配 data-[state=xxx]:foo-bar 形态，且 foo-bar 是 index.css 里的自定义动画类
      const offenders = [...source.matchAll(/data-\[state=[^\]]+\]:([a-z][\w-]*)/g)]
        .map((m) => m[1]!)
        .filter((cls) => custom.has(cls));
      expect(
        offenders,
        `${name}: Tailwind 不为自定义类名生成变体规则，动画会整条失效 → ${offenders.join(", ")}`,
      ).toEqual([]);
    });
  }
});

describe("index.css 里每个弹层动画类都有 [data-state=...] 选择器（F15）", () => {
  /**
   * 环境动效（ambient）不是弹层动画，不归 [data-state] 管。
   *
   * 它们挂在常驻元素上（格栅扫光、仪表瓦片顶线流光、骨架 shimmer、倒计时 pulse），
   * 没有 open / closed 两种状态，也就不可能有 [data-state=...] 选择器。
   * 2026-12-30 放宽为 Motion 6「仪器的呼吸」（DESIGN.md §6）后新增了前两条。
   * 新增环境动效时把它加到这个表里，不要为它造一个假的 data-state。
   */
  const AMBIENT_ANIMATIONS = new Set([
    "shimmer",
    "pulse-soft",
    "hero-grid-scan",
    "pulse-line-drift",
    "sparkline-trace",
    "bar-grow",
    "editorial-fade-up",
    "fetch-bar",
    // 证据链光路（ADR-0039 §8.3）：常驻环境动效 —— 光点沿光带流动，
    // 表达「光从事实流回原文」。方向另有静态箭头承载，不依赖这个动效。
    "evidence-beam-dot",
  ]);
  const custom = customAnimationClasses(CSS).filter((cls) => !AMBIENT_ANIMATIONS.has(cls));

  for (const cls of custom) {
    // tooltip 的 data-state 是 delayed-open / instant-open（Radix Tooltip 的取值），
    // 不走 open / closed，单独在下面断言。
    if (cls === "tooltip-pop") continue;
    it(`.${cls} 有 open 或 closed 状态选择器`, () => {
      expectMatch(
        `.${cls} 没有对应的 [data-state=...] 选择器，动画挂不上`,
        CSS,
        new RegExp(`\\.${cls}\\[data-state=["']?(open|closed)["']?\\]\\s*\\{`),
      );
    });
  }
});

describe("弹层出场动画的四个方向都齐（F15）", () => {
  for (const side of ["right", "left", "top", "bottom"]) {
    it(`${side} 方向的入场与出场选择器都在`, () => {
      expectMatch(
        `缺 .sheet-panel[data-state=open][data-side=${side}]`,
        CSS,
        new RegExp(`\\.sheet-panel\\[data-state=["']?open["']?\\]\\[data-side=["']?${side}["']?\\]\\s*\\{`),
      );
      expectMatch(
        `缺 .sheet-panel[data-state=closed][data-side=${side}]`,
        CSS,
        new RegExp(`\\.sheet-panel\\[data-state=["']?closed["']?\\]\\[data-side=["']?${side}["']?\\]\\s*\\{`),
      );
    });
  }

  it("四个方向的入场 / 出场 keyframes 都在", () => {
    for (const keyframe of [
      "panel-in-right",
      "panel-out-right",
      "panel-in-left",
      "panel-out-left",
      "panel-in-top",
      "panel-out-top",
      "panel-in-bottom",
      "panel-out-bottom",
    ]) {
      expectMatch(`缺 @keyframes ${keyframe}`, CSS, new RegExp(`@keyframes\\s+${keyframe}\\s*\\{`));
    }
  });

  it("遮罩的 open / closed 选择器都在", () => {
    expectMatch("缺 overlay open", CSS, /\.sheet-overlay\[data-state=["']?open["']?\]\s*\{/);
    expectMatch("缺 overlay closed", CSS, /\.sheet-overlay\[data-state=["']?closed["']?\]\s*\{/);
  });

  it("对话框的 open / closed 选择器都在", () => {
    expectMatch("缺 dialog open", CSS, /\.dialog-pop\[data-state=["']?open["']?\]\s*\{/);
    expectMatch("缺 dialog closed", CSS, /\.dialog-pop\[data-state=["']?closed["']?\]\s*\{/);
  });

  it("tooltip 的状态选择器在（它的 data-state 是 delayed-open / instant-open）", () => {
    expectMatch(
      "缺 tooltip 状态选择器",
      CSS,
      /\.tooltip-pop\[data-state=["']?(delayed-open|instant-open)["']?\]\s*\{/,
    );
  });
});

describe("sheet 面板带 data-side 属性（F15）", () => {
  it("SheetContent 写 data-side={side}", () => {
    expectMatch("sheet.tsx 缺 data-side={side}", SHEET, /data-side=\{side\}/);
  });

  it("SheetContent 不再挂 sheet-panel-from-* / sheet-panel-to-* 类名", () => {
    expect(
      /sheet-panel-(from|to)-/.test(SHEET),
      "sheet.tsx 仍挂旧的动画类名",
    ).toBe(false);
  });
});
