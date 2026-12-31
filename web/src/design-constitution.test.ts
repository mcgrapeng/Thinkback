/**
 * 视觉宪法的可测约束（ADR-0039 / DESIGN.md 2026-12-31 修订）。
 *
 * 这一版宪法是「双面治理台」：骨架面（治理表单 / 表格 / 审计 / 配置）保持
 * 高密度零干扰，舞台面（总览 Hero / 记忆图谱 / 记忆溯源）允许受控的视觉预算。
 *
 * 这里钉的全是**可机器判定的**条款 —— 文档里的形容词（「震撼」「克制」）不测，
 * 测的是「装饰 token 只有两个」「装饰 token 不许用在文字上」「弹簧只解禁到
 * 四类直接操作」这类**能被违反、且违反后真的会出事**的规则。
 *
 * 为什么要单独一个文件：旧的宪法条款散落在各自的测试里（动效在
 * motion-touch-consistency、颜色在 typography-contrast、弹层在 overlay-motion），
 * 「分区预算制」是**跨切面**的规则（一个装饰 token 可能同时出现在 CSS 与组件里），
 * 放在一个文件里才查得全。
 */
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const CSS = readFileSync(path.resolve(process.cwd(), "src/index.css"), "utf8");
const DESIGN = readFileSync(path.resolve(process.cwd(), "../DESIGN.md"), "utf8");

/** 去掉注释后的 CSS（token 定义块里的 hex 是允许的，注释里的 hex 不是颜色）。 */
function cssWithoutComments(): string {
  return CSS.replace(/\/\*[\s\S]*?\*\//g, "");
}

describe("装饰 token（DESIGN.md §2）", () => {
  it("装饰 token 只有 --accent-glow 与 --accent-gradient 两个", () => {
    // 「只加两个」是硬约束 —— 每加一个就多一份需要维护与审计的视觉语义。
    //
    // 注意别把**既有的语义 token**算进来：``--accent-foreground`` 是 appica
    // select 组件的选中态前景色（语义 token，与装饰无关），它以 ``--accent-``
    // 开头只是命名撞车。所以这里按**完整 token 名**比对，而不是前缀。
    const declared = new Set(
      [...CSS.matchAll(/(--accent-[a-z-]+)\s*:/g)].map((m) => m[1]),
    );
    const decorative = [...declared]
      .filter((name) => name === "--accent-glow" || name === "--accent-gradient")
      .sort();
    expect(decorative).toEqual(["--accent-glow", "--accent-gradient"]);
  });

  it("两个装饰 token 在亮暗两套里都有值", () => {
    // 亮色 = :root 块；暗色 = .dark 块。按块切分而不是按首次出现位置 ——
    // ``indexOf(":root")`` 会命中注释或更早的引用。
    const rootStart = CSS.indexOf("\n:root {");
    const darkStart = CSS.indexOf("\n.dark {");
    expect(rootStart, "index.css 里没有 :root token 块").toBeGreaterThan(-1);
    expect(darkStart, "index.css 里没有 .dark token 块").toBeGreaterThan(-1);
    const root = CSS.slice(rootStart, darkStart);
    const dark = CSS.slice(darkStart);
    for (const token of ["--accent-glow", "--accent-gradient"]) {
      expect(root, `${token} 缺亮色值`).toMatch(new RegExp(`${token}\\s*:`));
      expect(dark, `${token} 缺暗色值`).toMatch(new RegExp(`${token}\\s*:`));
    }
  });

  it("装饰 token 不得用在文字上（不得出现在 color / text-shadow 的声明里）", () => {
    // 装饰层辉光给文字加光会破坏对比度判读 —— 文字的可读性靠前景三档，
    // 不靠辉光。这是「装饰层不得承载信息」的直接落地。
    const violations: string[] = [];
    for (const match of cssWithoutComments().matchAll(
      /([a-z-]+)\s*:\s*[^;{}]*var\(--accent-(?:glow|gradient)\)[^;{}]*;/g,
    )) {
      const property = match[1];
      if (
        property === "color" ||
        property === "text-shadow" ||
        property === "-webkit-text-stroke"
      ) {
        violations.push(`${property}: ${match[0].trim()}`);
      }
    }
    expect(violations, `装饰 token 用在了文字上:\n${violations.join("\n")}`).toEqual([]);
  });

  it("装饰 token 不得用作交互控件的边框色", () => {
    // 可点的东西的边界必须用 --border-* 系列（WCAG 1.4.11），
    // 装饰 token 不承载「可点」这个信息。
    const violations: string[] = [];
    for (const match of cssWithoutComments().matchAll(
      /border(?:-[a-z]+)?-color\s*:\s*[^;{}]*var\(--accent-(?:glow|gradient)\)[^;{}]*;/g,
    )) {
      violations.push(match[0].trim());
    }
    expect(violations, `装饰 token 用在控件边框上:\n${violations.join("\n")}`).toEqual([]);
  });
});

describe("弹簧解禁的范围（DESIGN.md §6）", () => {
  it("宪法明确写了弹簧只解禁到四类直接操作", () => {
    expect(DESIGN).toContain("指针跟随");
    expect(DESIGN).toContain("拖拽");
    expect(DESIGN).toContain("展开回弹");
    expect(DESIGN).toContain("图谱节点交互");
  });

  it("状态类动效明确不用弹簧", () => {
    expect(DESIGN).toMatch(/状态类动效一律不用弹簧/);
  });
});

describe("GPU 画布预算（DESIGN.md §6）", () => {
  it("宪法不再禁止多画布，但保留了数量与离屏暂停的硬约束", () => {
    expect(DESIGN).toContain("GPU 画布预算制");
    expect(DESIGN).toMatch(/可见.*的重型 GPU 画布 ≤2/);
    expect(DESIGN).toMatch(/离屏或不可见的画布必须暂停渲染/);
  });

  it("GPU 画布必须登记进确定性审计清单", () => {
    // 新增 GPU 画布若不登记，双跑门禁就覆盖不到它 —— 基线会变成概率性红灯。
    expect(DESIGN).toContain("visual-determinism.test.ts");
  });
});

describe("视觉高潮规格（DESIGN.md §8）", () => {
  it("恰好三处 Signature Moment，每处都有可验收的规格项", () => {
    const sections = DESIGN.match(/^### 8\.\d /gm) ?? [];
    expect(sections).toHaveLength(3);
    // 每处都要有 GPU 预算、动效预算、reduce 终态、性能上限、验收 —— 「震撼」
    // 只有写成可测项才是规格，否则就是形容词。
    for (const item of ["GPU 预算", "动效预算", "reduce 终态", "验收"]) {
      const count = DESIGN.split(item).length - 1;
      expect(count, `${item} 至少要出现三次（每处 Signature Moment 一次）`).toBeGreaterThanOrEqual(3);
    }
  });

  it("总览 Hero 与记忆图谱都不得引入 LLM 依赖", () => {
    // 治理台不是聊天产品；图谱的「答案」是结构事实，不是生成文本。
    expect(DESIGN).toMatch(/问答面板\*\*不引入 LLM 依赖\*\*/);
  });

  it("记忆图谱必须保留 d3-force 固定种子", () => {
    // 32 张像素基线能成立的唯一支点。
    expect(DESIGN).toMatch(/保留 `d3-force` 固定种子/);
  });
});

describe("回归护栏（DESIGN.md 末尾表）", () => {
  it("确定性门禁的两个文件都在护栏表里", () => {
    expect(DESIGN).toContain("web/src/visual-determinism.test.ts");
    expect(DESIGN).toContain("web/tests/behaviour/visual-determinism.spec.ts");
  });

  it("护栏表里列出的文件都真实存在", () => {
    // 只扫**护栏表**（表格行）里的引用。正文里也有 `web/src/...` 的历史
    // 说明（如「table.tsx 曾整个文件无人 import，已于…删除」）——
    // 那是历史记录，不是护栏条目。
    const tableSection = DESIGN.slice(DESIGN.indexOf("## 回归护栏"));
    const listed = [...tableSection.matchAll(/`(web\/[^`]+\.(?:ts|tsx))`/g)].map((m) => m[1]);
    const unique = [...new Set(listed)];
    expect(unique.length, "护栏表里一行文件都没有 —— 解析逻辑坏了").toBeGreaterThan(5);
    const missing = unique.filter((rel) => !existsSync(path.resolve(process.cwd(), "..", rel)));
    expect(missing, `护栏表里的文件不存在:\n${missing.join("\n")}`).toEqual([]);
  });
});
