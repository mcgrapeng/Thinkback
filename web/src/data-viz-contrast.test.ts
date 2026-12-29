/** 数据可视化与非文字对比度（F3 / F4 / F5）回归。
 *
 * F3 未选中筛选 chip 边框 1.20:1：memories / tasks / govern 三页的 chip 未选中态都用
 *   `border-border`（#ebe7df on #fdfcf8）。--border 按 index.css 的分工只负责「层级
 *   分隔」，可交互部件边界该用 --border-strong（3.48:1）。WCAG 1.4.11 要求 ≥3:1。
 *   实测 chip 边框 rgb(235,231,223)。
 *
 * F4 热力图零值格与最小非零格 1.11:1：heatmap 用 `opacity: 0.15 + intensity * 0.85`
 *   编码强度。亮色下零值格 #f5f2ec、最小非零格 info@0.15 = #d9e9f3，对比 1.11:1 ——
 *   「0 次」和「1 次」分不开。opacity 要到 0.75 才与卡面达 3:1。
 *
 * F5 分布条 bg-neutral-strong 与轨道 2.09:1：--neutral-strong 设计用途是「条形 / 圆点
 *   等非文字图形」，但亮色值 #98a2b3 对轨道 #ebe7df 只有 2.09:1。暗色同 token 是
 *   7.45:1，只有亮色塌陷。
 *
 * 全部按 WCAG 2.x 相对亮度公式实算，不看色名。
 */
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const CSS = readFileSync(path.resolve(process.cwd(), "src/index.css"), "utf8");

function src(rel: string): string {
  return readFileSync(path.resolve(process.cwd(), rel), "utf8");
}

function code(rel: string): string {
  return src(rel)
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/^\s*\/\/.*$/gm, "");
}

/** 相对亮度（WCAG 2.x）。 */
function luminance(hex: string): number {
  const h = hex.replace("#", "").slice(0, 6);
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16) / 255);
  const lin = (c: number) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  return 0.2126 * lin(r!) + 0.7152 * lin(g!) + 0.0722 * lin(b!);
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi! + 0.05) / (lo! + 0.05);
}

/** 在 :root / .dark 块里取 token 的 hex 值。 */
function tokenValue(name: string, scope: ":root" | ".dark"): string {
  const block = CSS.match(new RegExp(`${scope.replace(".", "\\.")}\\s*\\{[\\s\\S]*?\\n\\}`))?.[0] ?? "";
  return block.match(new RegExp(`${name}:\\s*(#[0-9a-fA-F]{3,8})`))?.[1] ?? "";
}

/** sRGB 通道线性化（用于 alpha 合成后的对比度计算）。 */
function blend(fg: string, bg: string, alpha: number): string {
  const f = fg.replace("#", "").slice(0, 6);
  const b = bg.replace("#", "").slice(0, 6);
  const out = [0, 2, 4].map((i) =>
    Math.round(parseInt(f.slice(i, i + 2), 16) * alpha + parseInt(b.slice(i, i + 2), 16) * (1 - alpha)),
  );
  return `#${out.map((v) => v.toString(16).padStart(2, "0")).join("")}`;
}

describe("F3 未选中 chip 边框 ≥3:1（WCAG 1.4.11）", () => {
  const CHIP_PAGES = [
    ["memories", "src/pages/memories.tsx"],
    ["tasks", "src/pages/tasks.tsx"],
    ["govern", "src/pages/govern.tsx"],
  ] as const;

  for (const [name, file] of CHIP_PAGES) {
    it(`${name} 的 chip 未选中态用 border-border-strong（不是 border-border）`, () => {
      const source = code(file);
      // 未选中分支形如 `"border-border text-foreground-muted hover:..."`
      expect(source, `${name} 未选中 chip 仍用 border-border`).not.toMatch(
        /"border-border text-foreground-muted/,
      );
      expect(source, `${name} 未选中 chip 应改用 border-border-strong`).toMatch(
        /border-border-strong text-foreground-muted/,
      );
    });
  }

  it("--border-strong 对主底 ≥3:1（可交互部件边界的依据）", () => {
    expect(
      contrast(tokenValue("--border-strong", ":root"), tokenValue("--background", ":root")),
    ).toBeGreaterThanOrEqual(3);
  });

  it("--border-strong 对卡面也 ≥3:1（chip 可能落在卡面上）", () => {
    expect(
      contrast(tokenValue("--border-strong", ":root"), tokenValue("--card", ":root")),
    ).toBeGreaterThanOrEqual(3);
  });

  it("--border 本身仍允许低于 3:1（它只负责层级分隔，不回归）", () => {
    // 这是分工的另一半：不能为了过 3:1 把 --border 整体提档，那会让所有分隔线变成硬线。
    expect(tokenValue("--border", ":root")).not.toBe(tokenValue("--border-strong", ":root"));
  });

  it("可交互按钮的边界用 border-border-strong（2026-12-29）", () => {
    // 旧实现：memories 页「Quick switch ⌘K」与 integration 页「copy」按钮用
    // border-border（#ebe7df on #fdfcf8 = 1.20:1）—— 边界几乎不可见，而这两个
    // 都是每天点多次的高频按钮。DESIGN.md §2「凡是可点的东西的边界必须用
    // --border-strong / --input，WCAG 1.4.11 要求 ≥3:1」。
    //
    // 断言的是「这两个具体控件」—— 上一轮的 chip 修复只覆盖了筛选 chip，
    // 同类的独立按钮漏掉了。
    //
    // 只查 <button> / <a>：<kbd> 键盘提示不是可交互部件，它的边界只是排版
    // 分隔，WCAG 1.4.11 不适用。
    const cases: Array<[string, string]> = [
      ["memories「Quick switch」", "src/pages/memories.tsx"],
      ["integration「copy」", "src/pages/integration.tsx"],
    ];
    for (const [name, file] of cases) {
      const source = code(file);
      // 取每个 <button …> / <a …> 开标签内的 className
      const offenders = [
        ...source.matchAll(/<(?:button|a)\b[^>]*className="([^"]*)"/g),
      ]
        .map((m) => m[1]!)
        .filter((cls) => /\bborder border-border(?![-\w])/.test(cls));
      expect(offenders, `${name} 仍用 border-border 作可交互边界`).toEqual([]);
    }
  });
});

describe("F4 热力图零值格与最小非零格可分辨", () => {
  const HEATMAP = code("src/components/heatmap.tsx");

  /** 读取强度下限常量。抽成常量比内联公式好，所以测试不锁字面量表达式。 */
  function intensityFloor(): number {
    const match = HEATMAP.match(/const INTENSITY_FLOOR = ([\d.]+)/);
    expect(match, "找不到 INTENSITY_FLOOR 常量").not.toBeNull();
    return Number(match![1]);
  }

  it("强度下限是具名常量（不是内联在 style 里的魔法数）", () => {
    expect(HEATMAP).toMatch(/const INTENSITY_FLOOR/);
  });

  it("强度下限不再是 0.15（那与零值格只差 1.11:1）", () => {
    expect(intensityFloor(), "下限与零值格几乎同色").toBeGreaterThan(0.15);
  });

  it("最小非零格对卡面 ≥1.5:1（与零值格有可见差）", () => {
    const floor = intensityFloor();
    const card = tokenValue("--card", ":root");
    const info = tokenValue("--info", ":root");
    expect(
      contrast(blend(info, card, floor), card),
      `下限 ${floor} 渲染出的颜色对卡面太浅`,
    ).toBeGreaterThanOrEqual(1.5);
  });

  it("最小非零格对零值格 ≥1.5:1（这是 F4 的核心：0 次 vs 1 次）", () => {
    const floor = intensityFloor();
    const card = tokenValue("--card", ":root");
    const zero = tokenValue("--background-muted", ":root");
    const info = tokenValue("--info", ":root");
    expect(
      contrast(blend(info, card, floor), zero),
      "「0 次」与「1 次」必须能分辨",
    ).toBeGreaterThanOrEqual(1.5);
  });

  it("暗色下同样成立（两个模式都要过）", () => {
    const floor = intensityFloor();
    const card = tokenValue("--card", ".dark");
    const zero = tokenValue("--background-muted", ".dark");
    const info = tokenValue("--info", ".dark");
    expect(contrast(blend(info, card, floor), zero)).toBeGreaterThanOrEqual(1.5);
  });

  it("零值格仍走 bg-background-muted（不回归 A6）", () => {
    expect(HEATMAP).toMatch(/v === 0 \? "bg-background-muted"/);
  });

  it("图例色带的最低档跟随新下限（否则图例与实际编码不符）", () => {
    const floor = intensityFloor();
    const steps = HEATMAP.match(/const LEGEND_STEPS = \[([\d.,\s]+)\]/)?.[1] ?? "";
    const values = steps.split(",").map((s) => Number(s.trim())).filter((n) => !Number.isNaN(n));
    expect(values.length, "找不到图例色带档位").toBeGreaterThan(0);
    expect(Math.min(...values), "图例最低档应等于编码下限").toBeCloseTo(floor, 2);
  });

  it("图例色带最高档为 1（不回归：最强一档仍是不透明）", () => {
    const steps = HEATMAP.match(/const LEGEND_STEPS = \[([\d.,\s]+)\]/)?.[1] ?? "";
    const values = steps.split(",").map((s) => Number(s.trim())).filter((n) => !Number.isNaN(n));
    expect(Math.max(...values)).toBe(1);
  });
});

describe("F5 分布条中性色对轨道 ≥3:1", () => {
  const BARS = code("src/components/distribution-bars.tsx");

  it("中性条不再用 bg-neutral-strong（亮色下对轨道 2.09:1）", () => {
    expect(BARS, "仍有 bg-neutral-strong").not.toContain("bg-neutral-strong");
  });

  it("轨道底色与条色的组合对卡面 ≥3:1", () => {
    // 条色取中性档里能达到 3:1 的那一档；轨道是 --background-strong。
    const card = tokenValue("--card", ":root");
    const track = tokenValue("--background-strong", ":root");
    const neutral = tokenValue("--neutral", ":root");
    expect(contrast(neutral, card), "--neutral 对卡面").toBeGreaterThanOrEqual(3);
    expect(contrast(neutral, track), "--neutral 对轨道").toBeGreaterThanOrEqual(3);
  });

  it("暗色下中性条对轨道 ≥3:1", () => {
    const track = tokenValue("--background-strong", ".dark");
    const neutral = tokenValue("--neutral", ".dark");
    expect(contrast(neutral, track)).toBeGreaterThanOrEqual(3);
  });

  it("--neutral-strong 仍是独立 token，但 govern 卡片左边框不再用它", () => {
    expect(CSS).toMatch(/--neutral-strong:/);
    // 旧实现 govern 的重建卡片左边框用 border-l-neutral-strong：亮色 #98a2b3
    // 对卡面实测 2.51:1，低于 WCAG 1.4.11 的 3:1。那个边框是装饰性的
    // （标题已说明是「重建」），但装饰在低对比度下也等于消失 ——
    // 高对比偏好用户看不到这个分组标记。
    // 改为 border-l-neutral（对卡面 10.30:1）。断言改的是**对比度**，
    // 不是具体类名：以后换 token 也不该被这条测试拦住。
    const govern = code("src/pages/govern.tsx");
    expect(govern, "govern 仍在用 border-l-neutral-strong").not.toContain("border-l-neutral-strong");
    expect(govern, "govern 的重建卡片左边框应改用达标的 neutral 档").toContain(
      "border-l-neutral",
    );
    const card = tokenValue("--card", ":root");
    const neutral = tokenValue("--neutral", ":root");
    expect(contrast(neutral, card), "--neutral 对卡面").toBeGreaterThanOrEqual(3);
  });

  it("时间轴圆点不用 bg-neutral-strong（亮色对卡面 2.51–2.58:1，低于 3:1）", () => {
    // 旧实现 audit / overview 的时间轴圆点用 bg-neutral-strong：亮色 #98a2b3 对卡面
    // 实测 2.51（audit 12×12px）/ 2.58（overview 10×10px），低于 WCAG 1.4.11 的 3:1；
    // 暗色同 token 7.45–7.74 达标，所以问题只在亮色、也只在时间轴。
    // 分布条当初做过同样修正（F5），圆点漏了。
    const card = tokenValue("--card", ":root");
    const neutralStrong = tokenValue("--neutral-strong", ":root");
    expect(
      contrast(neutralStrong, card),
      "--neutral-strong 对卡面应低于 3:1（否则本条断言失去意义）",
    ).toBeLessThan(3);
    for (const file of ["src/pages/audit.tsx", "src/pages/overview.tsx"]) {
      expect(code(file), `${file} 圆点仍用 bg-neutral-strong`).not.toContain("bg-neutral-strong");
    }
  });
});

/**
 * F6 分类色与状态色分离（2026-12-21）。
 *
 * 旧实现把两个维度混在同一套颜色里：
 *   - 记忆状态「有效」用 success（绿），分类维度「普通」也用 success（绿）
 *     → 同一页两个语义无关的维度共用一个颜色，读者无法从颜色反推含义。
 *   - 记忆状态 4 段里已取代 / 已删除 / 已抑制 三段全是 neutral
 *     → 条形图里三段完全无法区分，「有效」反而是唯一有颜色的那段。
 *
 * 修法：引入独立的一套分类色 --cat-1..6，与状态色物理隔离；
 * 状态色只留给真正的状态维度（任务状态、告警徽章）。
 *
 * 断言的是**对比度**与**语义隔离**，不是具体类名 ——
 * 以后换配色不该被这条测试拦住，但如果又把状态色用回分类维度，它必须响。
 */
describe("F6 分类色与状态色分离", () => {
  const BARS = code("src/components/distribution-bars.tsx");

  /** 从源码里取出某个维度用到的条形色类名。 */
  function barsOf(constantName: string): string[] {
    const block = BARS.match(
      new RegExp(`export const ${constantName} = \\[([\\s\\S]*?)\\n\\] as const;`),
    )?.[1];
    expect(block, `找不到 ${constantName}`).toBeTruthy();
    return [...block!.matchAll(/bar:\s*"(bg-[\w-]+)"/g)].map((m) => m[1]!);
  }

  const CATEGORICAL_DIMENSIONS = [
    "MEMORY_STATUS_ORDER",
    "CLASSIFICATION_ORDER",
    "SOURCE_TYPE_ORDER",
  ] as const;

  for (const name of CATEGORICAL_DIMENSIONS) {
    it(`${name} 不用状态色（状态色只留给状态维度）`, () => {
      const bars = barsOf(name);
      expect(bars.length, `${name} 没有读到条形色`).toBeGreaterThan(1);
      for (const bar of bars) {
        expect(bar, `${name} 的 ${bar} 是状态色`).not.toMatch(
          /^bg-(success|error|warning|info|neutral|violet)$/,
        );
      }
    });
  }

  it("同一维度内没有两段同色（否则条形图里分不开）", () => {
    for (const name of CATEGORICAL_DIMENSIONS) {
      const bars = barsOf(name);
      expect(new Set(bars).size, `${name} 有重复色`).toBe(bars.length);
    }
  });

  it("记忆状态四段四色（旧实现是 1×success + 3×neutral）", () => {
    const bars = barsOf("MEMORY_STATUS_ORDER");
    expect(bars.length).toBe(4);
    expect(new Set(bars).size).toBe(4);
  });

  it("任务状态仍用状态色（状态维度不改）", () => {
    const bars = barsOf("TASK_STATUS_ORDER");
    expect(bars).toContain("bg-error"); // 失败
    expect(bars).toContain("bg-info"); // 运行中
    expect(bars).toContain("bg-success"); // 已完成
  });

  it("记忆筛选 chip 的圆点色从 MEMORY_STATUS_ORDER 派生（同一维度两处必须同色）", () => {
    // 旧实现的 memories 页筛选 chip 另写了一份颜色（success / neutral / warning /
    // error），与总览分布条的 cat-1..4 完全不同 —— 同一维度（记忆状态）在两处
    // 颜色不同，读者无法从颜色反推含义；而且「已抑制」被染成错误红，把一个
    // 正常的抑制动作读成故障。
    //
    // 现在 chip 从 MEMORY_STATUS_ORDER 派生，所以这里钉的是「派生」这件事本身：
    // 源码里不应再出现硬编码的状态色圆点。
    const memories = code("src/pages/memories.tsx");
    expect(memories, "chip 圆点色不再从 MEMORY_STATUS_ORDER 派生").toContain(
      "MEMORY_STATUS_ORDER",
    );
    // chip 圆点不得硬编码状态色（分类维度不用状态色，F6 同一原则）
    const chipBlock = memories.match(
      /const STATUS_CHIPS[^=]*=\s*\[[\s\S]*?\n\];/,
    )?.[0] ?? "";
    expect(chipBlock, "找不到 STATUS_CHIPS 定义").not.toBe("");
    for (const statusColor of ["success", "error", "warning", "info", "neutral", "violet"]) {
      expect(chipBlock, `chip 圆点用了状态色 ${statusColor}`).not.toContain(
        `bg-${statusColor}`,
      );
    }
  });

  it("分类色 token 存在且亮暗两套都定义了 6 档", () => {
    for (const scope of [":root", ".dark"] as const) {
      for (let i = 1; i <= 6; i++) {
        expect(tokenValue(`--cat-${i}`, scope), `${scope} 缺 --cat-${i}`).not.toBe("");
      }
    }
  });

  it("分类色对卡面与轨道 ≥3:1（WCAG 1.4.11 非文字对比）", () => {
    for (const scope of [":root", ".dark"] as const) {
      const card = tokenValue("--card", scope);
      const track = tokenValue("--background-strong", scope);
      for (let i = 1; i <= 6; i++) {
        const color = tokenValue(`--cat-${i}`, scope);
        expect(contrast(color, card), `${scope} --cat-${i} 对卡面`).toBeGreaterThanOrEqual(3);
        expect(contrast(color, track), `${scope} --cat-${i} 对轨道`).toBeGreaterThanOrEqual(3);
      }
    }
  });

  it("分类色在亮暗两套里权重顺序一致（主题切换后分类不变）", () => {
    // 不变量是「对各自背景的对比度排序」，不是绝对亮度 ——
    // 亮色卡面是白（高亮度）、暗色卡面近黑（低亮度），
    // 同一颜色在两种背景上的绝对亮度排序天然不同，比亮度没有意义。
    // 真正要保证的是：cat-1 在亮色是最轻的一档，在暗色也得是最轻的一档，
    // 否则主题一切换，读者会以为「普通」变成了「敏感」。
    const rank = (scope: ":root" | ".dark") => {
      const card = tokenValue("--card", scope);
      return [1, 2, 3, 4, 5, 6]
        .map((i) => ({ i, c: contrast(tokenValue(`--cat-${i}`, scope), card) }))
        .sort((a, b) => a.c - b.c)
        .map((x) => x.i);
    };
    expect(rank(".dark")).toEqual(rank(":root"));
  });
});
