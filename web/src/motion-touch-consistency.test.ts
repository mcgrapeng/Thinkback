/** 动效与触屏复位的一致性（F6 / F7 / F8 / F14）回归。
 *
 * F6 `pointer-coarse:min-h-11` 六处冗余：`button.tsx` / `input.tsx` / `select.tsx` /
 *   `tabs.tsx` / `layout.tsx` 都写成 `min-h-11 pointer-coarse:min-h-11`。两者值相同
 *   （`calc(var(--spacing) * 11)`），构建产物里 `.min-h-11` 在 54262 位、
 *   `@media(pointer:coarse)` 在 82627 位 —— 后者对前者零改变。
 *   副作用：button.tsx 的 sm 变体注释声称「鼠标设备保持 h-8 的紧凑视觉」，但
 *   `min-h-11` 无条件生效，`min-height` 压过 `height`，桌面实测也是 44px。
 *
 * F7 动效 token 声明了但没用：`--duration-fast` / `--duration-base` / `--duration-slow`
 *   / `--ease-in-out` 全部 0 次引用，实际 animation 简写里硬编码 7 种时长 + 4 种缓动。
 *   index.css 的注释说「统一成三档时长 + 两条缓动」，与实际不符。
 *   另有 `animate-fade-up`（0 引用，与 `animate-editorial-fade-up` 重复）、
 *   `deltaAriaDirection`（0 引用）、`ui/table.tsx`（0 引用，整个组件是死代码）。
 *
 * F8 触屏 `@media (hover: none)` 复位块误伤常驻声明：Tailwind v4.3.3 的内置 hover
 *   变体自带 `(hover: hover)` 守卫（源码 `i.static("hover", p => { p.nodes = [H("&:hover",
 *   [B("@media", "(hover: hover)", p.nodes)])] })`），实测 11 条 `hover:` 工具类全在
 *   media 块内、裸露 0 条；触屏下强制 `:hover` 时 `hover:bg-background-muted` 不生效。
 *   而未分层的复位块 `*:hover { translate: none; box-shadow: none; text-decoration-line:
 *   none }` 仍在误伤三类常驻声明（CDP forcePseudoState 实测）：
 *     - 对话框 shadow-lg → none
 *     - govern「任务监控」链接的常驻 underline → none
 *     - 对话框 -translate-x/y-1/2 居中 → none
 *
 * F14 静态卡片带 hover 反应：audit.tsx 的审计卡有 `hover:shadow-md`，但 card.tsx 的
 *   注释明确说「静态卡片不该对指针有反应」并移除了 elevated 的 hover。实测该卡
 *   `tabIndex=-1`、`role=null`，不可交互。
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const CSS = readFileSync(path.resolve(process.cwd(), "src/index.css"), "utf8");
/** 剥掉注释后的 CSS：注释里会复述旧实现的写法（那不是代码里还有）。 */
const CSS_CODE = CSS.replace(/\/\*[\s\S]*?\*\//g, "");

function src(rel: string): string {
  return readFileSync(path.resolve(process.cwd(), rel), "utf8");
}

function code(rel: string): string {
  return src(rel)
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/^\s*\/\/.*$/gm, "");
}

function walk(dir: string): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir)) {
    const full = path.join(dir, entry);
    if (statSync(full).isDirectory()) out.push(...walk(full));
    else if (/\.tsx?$/.test(entry)) out.push(full);
  }
  return out;
}

/** 生产源码（不含测试文件：测试里本来就含被断言的字面量）。 */
const SRC_FILES = walk(path.resolve(process.cwd(), "src")).filter((f) => !/\.test\.tsx?$/.test(f));

describe("F6 触达尺寸不带冗余的 pointer-coarse 变体", () => {
  it("生产代码里没有 pointer-coarse:min-h-11（与无条件 min-h-11 同值，零作用）", () => {
    const offenders: string[] = [];
    for (const file of SRC_FILES) {
      const source = code(path.relative(process.cwd(), file));
      if (source.includes("pointer-coarse:min-h-11")) {
        offenders.push(path.relative(process.cwd(), file));
      }
    }
    expect(offenders).toEqual([]);
  });

  it("min-h-11 仍保留（触达尺寸本身不回归）", () => {
    for (const rel of [
      "src/components/ui/button.tsx",
      "src/components/ui/input.tsx",
      "src/components/ui/select.tsx",
      "src/components/ui/tabs.tsx",
    ]) {
      expect(code(rel), rel).toContain("min-h-11");
    }
  });

  it("button.tsx 的 sm 变体注释不再声称鼠标设备保持 32px（实测是 44px）", () => {
    // 剥注释：新的注释里会复述那句旧话来说明它错在哪。
    const raw = code("src/components/ui/button.tsx");
    expect(raw, "注释与实现不符").not.toMatch(/鼠标设备保持 h-8 的紧凑视觉/);
  });

  it("触达尺寸的注释说明 min-height 压过 height（44px 是所有设备的下限）", () => {
    const raw = src("src/components/ui/button.tsx");
    expect(raw).toMatch(/min-height|压过|所有设备/);
  });
});

describe("F7 动效 token 真的被用上", () => {
  /** 取 :root 块（token 定义处）之外的部分 —— 只有那里的引用才算真使用。 */
  function cssWithoutTokenBlocks(): string {
    return CSS.replace(/\/\*[\s\S]*?\*\//g, "")
      .replace(/:root\s*\{[\s\S]*?\n\}/, "")
      .replace(/\.dark\s*\{[\s\S]*?\n\}/, "");
  }

  const body = cssWithoutTokenBlocks();

  for (const token of ["--duration-fast", "--duration-base", "--duration-slow", "--duration-editorial"]) {
    it(`${token} 至少被引用一次（声明了不用等于没统一）`, () => {
      expect(body, `${token} 零引用`).toContain(`var(${token})`);
    });
  }

  it("--ease-in-out 已删除（从未被引用；循环动画用的是 CSS 关键字 ease-in-out）", () => {
    expect(CSS).not.toMatch(/--ease-in-out:/);
    expect(body).not.toContain("var(--ease-in-out)");
  });

  it("--ease-out / --ease-in 仍在（出场与入场各一条）", () => {
    expect(CSS).toMatch(/--ease-out:/);
    expect(CSS).toMatch(/--ease-in:/);
    expect(body).toContain("var(--ease-out)");
    expect(body).toContain("var(--ease-in)");
  });

  it("animation 简写里不再硬编码毫秒时长（全部走 token）", () => {
    const hardcoded = [...body.matchAll(/animation:\s*[\w-]+\s+(\d+(?:\.\d+)?ms)/g)].map((m) => m[1]);
    expect(hardcoded, `仍硬编码时长: ${hardcoded.join(", ")}`).toEqual([]);
  });

  it("animation 简写里不再硬编码 cubic-bezier（全部走 token）", () => {
    const hardcoded = [...body.matchAll(/animation:[^;]*?(cubic-bezier\([^)]*\))/g)].map((m) => m[1]);
    expect(hardcoded, `仍硬编码缓动: ${hardcoded.join(", ")}`).toEqual([]);
  });

  it("循环动画（shimmer / pulse）允许写秒级时长（不是过渡时长）", () => {
    // 这两条是 infinite 循环，不是状态过渡，不该被三档 token 约束。
    expect(body).toMatch(/shimmer\s+[\d.]+s\s+ease-in-out\s+infinite/);
    expect(body).toMatch(/pulse-soft\s+[\d.]+s\s+ease-in-out\s+infinite/);
  });

  it("三档时长 token 仍声明（fast / base / slow）", () => {
    for (const token of ["--duration-fast", "--duration-base", "--duration-slow"]) {
      expect(CSS).toMatch(new RegExp(`${token}:`));
    }
  });

  it("出场的时长短于入场（exit-faster-than-enter）", () => {
    const fast = Number(CSS.match(/--duration-fast:\s*(\d+)ms/)?.[1]);
    const base = Number(CSS.match(/--duration-base:\s*(\d+)ms/)?.[1]);
    const slow = Number(CSS.match(/--duration-slow:\s*(\d+)ms/)?.[1]);
    expect(fast).toBeLessThan(base);
    expect(base).toBeLessThan(slow);
  });

  it("组件里的过渡时长走 token（不写 Tailwind 字面量 duration-150 / duration-200）", () => {
    // 2026-12-29：CSS 侧的 animation 简写早就钉了「不硬编码毫秒」，但
    // **组件类名里的 duration-150 / duration-200 从来没被管过** ——
    // 于是 button.tsx / heatmap.tsx / layout.tsx 三处各写各的字面量，
    // 全站时长实际有 5 种，与 DESIGN.md §6「四档时长 + 两条缓动」冲突。
    //
    // 现在统一成 duration-[var(--duration-*)] + ease-[var(--ease-*)]。
    // 断言扫所有生产 tsx：出现 duration-<数字> 或 ease-out / ease-in 这类
    // Tailwind 内置缓动就报出来（ease-in-out 是 CSS 关键字，只在循环动画里
    // 用，而循环动画写在 index.css 里，不在 tsx 里）。
    const offenders: string[] = [];
    for (const file of SRC_FILES) {
      // motion-tokens.ts 是令牌本身的定义处（--ease-out 的字符串），
      // 不是「组件里硬编码缓动」，排除掉。
      if (file.endsWith("motion-tokens.ts")) continue;
      const source = code(path.relative(process.cwd(), file));
      // 去掉注释，避免把说明文字当成类名
      let stripped = source.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/[^\n]*/g, "");
      // 先摘掉「走令牌」的形式（duration-[var(--duration-fast)] / ease-[var(--ease-out)]），
      // 剩下的才是 Tailwind 内置字面量。
      stripped = stripped
        .replace(/duration-\[var\(--[a-z-]+\)\]/g, "")
        .replace(/ease-\[var\(--[a-z-]+\)\]/g, "")
        .replace(/ease-\[cubic-bezier\([^)]*\)\]/g, "");
      const hits = [
        ...stripped.matchAll(/\bduration-(\d+)\b/g),
        ...stripped.matchAll(/\bease-(out|in)\b/g),
      ].map((m) => m[0]);
      if (hits.length) {
        offenders.push(`${path.relative(process.cwd(), file)}: ${[...new Set(hits)].join(", ")}`);
      }
    }
    expect(offenders, `仍有硬编码时长/缓动:\n${offenders.join("\n")}`).toEqual([]);
  });

  it("品牌描边光带是常驻环境动效（DESIGN.md §6「常驻环境动效」）", () => {
    // 2026-12-30：DESIGN.md 把「不做常驻循环动画」放宽为 Motion 6「仪器的呼吸」——
    // 常驻环境动效与只传递真实状态的状态动效分开。三处 BorderBeam（hero / 引导弹层 /
    // 需关注告警区）现在都是常驻绕边（不传 revealOn）。
    //
    // 它们的安全网是 reduced-motion：appica 的 border-beam 自带
    // `motion-safe:animate-border-beam motion-reduce:hidden`，而本文件的全局
    // reduced-motion 兜底块把 animation-duration 压到 0.01ms。
    // 断言：三处仍然存在，且**都不带** revealOn（一旦有人改回去就红，
    // 反向锁定新决定）。
    const beams: Array<[string, string]> = [
      ["src/components/overview-hero.tsx", "hero"],
      ["src/components/onboarding-dialog.tsx", "onboarding"],
      ["src/pages/overview.tsx", "需关注告警区"],
    ];
    for (const [file, name] of beams) {
      const source = code(file);
      const blocks = [...source.matchAll(/<BorderBeam[\s\S]*?\/>/g)].map((m) => m[0]);
      expect(blocks.length, `${name} 找不到 BorderBeam`).toBeGreaterThan(0);
      for (const block of blocks) {
        expect(block, `${name} 的 BorderBeam 被改回了悬停才亮`).not.toContain("revealOn=");
      }
    }
  });

  it("常驻环境动效都带 reduced-motion 终态（§6 预算约束）", () => {
    // 常驻动画的安全网是全局 reduced-motion 兜底块（见 reduced-motion.test.ts）。
    // 这里只断言：本次新增的两条环境动效确实用了 animation 简写（而不是 JS 里
    // 的 requestAnimationFrame 循环——后者不被 CSS 兜底管住）。
    expect(CSS).toMatch(/\n\s*animation:\s*hero-grid-scan\s+[\d.]+s\s+linear\s+infinite/);
    expect(CSS).toMatch(/\n\s*animation:\s*pulse-line-drift\s+[\d.]+s\s+linear\s+infinite/);
  });
});

describe("F7 死代码已清", () => {
  it("animate-fade-up 不再定义（与 animate-editorial-fade-up 重复，零引用）", () => {
    expect(CSS).not.toMatch(/\.animate-fade-up\s*\{/);
  });

  it("animate-editorial-fade-up 仍保留（18 处在用）", () => {
    expect(CSS).toMatch(/\.animate-editorial-fade-up\s*\{/);
  });

  it("deltaAriaDirection 已删除（零引用）", () => {
    expect(code("src/lib/delta-tone.ts")).not.toContain("deltaAriaDirection");
  });

  it("deltaTone / deltaToneClass 仍在（overview 的 delta 角标依赖）", () => {
    const source = code("src/lib/delta-tone.ts");
    expect(source).toContain("export function deltaTone(");
    expect(source).toContain("export function deltaToneClass(");
  });

  it("ui/table.tsx 已删除（整个组件零引用）", () => {
    expect(() => readFileSync(path.resolve(process.cwd(), "src/components/ui/table.tsx"), "utf8")).toThrow();
  });

  it("没有生产代码 import ui/table", () => {
    const offenders = SRC_FILES.filter((f) =>
      code(path.relative(process.cwd(), f)).includes('from "@/components/ui/table"'),
    ).map((f) => path.relative(process.cwd(), f));
    expect(offenders).toEqual([]);
  });
});

describe("F8 触屏复位块已移除", () => {
  it("CSS 里没有 @media (hover: none) 复位块", () => {
    expect(CSS_CODE).not.toMatch(/@media\s*\(hover:\s*none\)/);
  });

  it("自写的 hover 规则仍包在 (hover: hover) 里（row-hover-warm 的语义不回归）", () => {
    const rule = CSS.match(/\.row-hover-warm:hover\s*\{[^}]*\}/)?.[0] ?? "";
    expect(rule).not.toBe("");
    const ruleIndex = CSS.indexOf(rule);
    const mediaIndex = CSS.lastIndexOf("@media (hover: hover)", ruleIndex);
    expect(mediaIndex, "row-hover-warm:hover 必须在 @media (hover: hover) 之内").toBeGreaterThan(-1);
  });

  it("没有把 hover 变体改坏（@custom-variant hover 会让悬停整体消失）", () => {
    expect(CSS.replace(/\/\*[\s\S]*?\*\//g, "")).not.toMatch(/@custom-variant\s+hover\b/);
  });

  it("kpi-tile-hover 已删除（零引用）", () => {
    expect(CSS_CODE).not.toMatch(/\.kpi-tile-hover/);
  });
});

describe("F14 静态卡片不对指针有反应", () => {
  it("audit.tsx 的审计卡不再有 hover:shadow-md", () => {
    expect(code("src/pages/audit.tsx")).not.toContain("hover:shadow-md");
  });

  it("Card 组件的 elevated 仍无 hover（不回归）", () => {
    const card = code("src/components/ui/card.tsx");
    expect(card).not.toMatch(/hover:shadow/);
  });

  it("Button 的 hover 上浮仍在（可交互部件的反应不误删）", () => {
    expect(code("src/components/ui/button.tsx")).toContain("hover:-translate-y-px");
  });
});
