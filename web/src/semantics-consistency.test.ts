/** 语义与配色一致性（F9 / F10 / F11 / F13 / F15）回归。
 *
 * F9 桌面记忆行主 button 的 `aria-label` 吞掉整段记忆正文：`aria-label` 会整体覆盖
 *   内部文本，读屏只读「打开记忆 mem_001」，而 button 内部有记忆正文、用户、scope、
 *   状态、分类共 9 项。实测可访问名 = "打开记忆 mem_001"，innerText 有 80+ 字。
 *   移动端同一行的 button 没有 aria-label，读屏能读正文 —— 同一份数据两种体验。
 *
 * F10 移动端记忆卡缺 user_id：实测移动卡文本「☐ 用户偏好使用极简暗色主题的代码编辑器。
 *   有效 无槽位 · 2026/09/28 14:32:11 · 47×」，hasUserId=false。桌面行有 u_8421。
 *   这是 2026-09 报告 F1 认定的 P0（治理台核心实体「谁的记忆」不可见），桌面修了，
 *   移动端漏了。
 *
 * F11 英文微文案与中文界面混杂：界面 lang="zh-CN"，实测页面上 30 处纯英文片段
 *   （stable / next refresh / needs attention / tasks / % used / last sync / just now /
 *   recalled / never / copy）。标签已做中英混排处理，数据旁白却仍是英文。
 *
 * F13 Sparkline 填充色与描边色不同源：渐变用 `stopColor="currentColor"`，而 currentColor
 *   取自 svg 的 `color`（--foreground），描边却是 strokeClass 指定的色。实测 FAILED
 *   指标描边 rgb(194,38,27) 红、填充 rgb(54,65,83) 灰 —— 语义色只应用了一半。
 *
 * F15 overview 的 FAILED 指标语义色错配：声明 `tone: "warning"`，渲染时却
 *   `pulse.tone === "warning" ? "text-error"`。实测数字 rgb(194,38,27)（error 红），
 *   紧邻的「需关注」徽章是 warning 橙 —— 同一状态两种色。
 *
 * F12（10px / 11px 字号）的断言不在本文件：修复与护栏由 typography-contrast.test.ts
 * 与 display-type-scale.test.ts 承担，重复断言会让本文件依赖别人的改动。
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
    .replace(/^\s*\/\/.*$/gm, "");
}

const MEMORIES = code("src/pages/memories.tsx");
const OVERVIEW = code("src/pages/overview.tsx");
const STALE = code("src/components/stale-indicator.tsx");
const SPARKLINE = code("src/components/sparkline.tsx");

/** 取出带某 aria-label / role 标记的 button 开标签。 */
function buttonTag(source: string, marker: string): string {
  const anchor = source.indexOf(marker);
  expect(anchor, `找不到 ${marker}`).toBeGreaterThan(-1);
  const open = source.lastIndexOf("<button", anchor);
  let depth = 0;
  let quote: string | null = null;
  for (let i = open; i < source.length; i++) {
    const ch = source[i]!;
    if (quote) {
      if (ch === quote) quote = null;
      continue;
    }
    if (ch === '"' || ch === "'" || ch === "`") {
      quote = ch;
      continue;
    }
    if (ch === "{") depth++;
    else if (ch === "}") depth--;
    else if (ch === ">" && depth === 0) return source.slice(open, i + 1);
  }
  throw new Error("button 开标签没有闭合");
}

describe("F9 行主体 button 的可访问名不吞正文", () => {
  /** 桌面行主 button：`select-text` 是它独有的标记（移动卡片的主 button 没有）。 */
  function desktopRowButton(): string {
    return buttonTag(MEMORIES, "select-text");
  }

  it("桌面行主 button 不再用 aria-label（那会覆盖内部 9 项内容）", () => {
    const tag = desktopRowButton();
    expect(tag, "aria-label 会让读屏只读标签，读不到记忆正文").not.toMatch(/aria-label=/);
  });

  it("动作提示改用 aria-describedby（可访问名仍是内容）", () => {
    expect(desktopRowButton()).toMatch(/aria-describedby=/);
  });

  it("aria-describedby 指向一个真实的 sr-only 元素", () => {
    const tag = desktopRowButton();
    const id = tag.match(/aria-describedby="([^"]+)"/)?.[1];
    expect(id, "aria-describedby 必须是字面量 id").toBeDefined();
    expect(MEMORIES, `找不到 id=${id} 的描述元素`).toMatch(
      new RegExp(`id="${id}"[\\s\\S]{0,120}sr-only`),
    );
  });

  it("描述文案是「打开详情」语义（不是记忆 ID）", () => {
    const tag = desktopRowButton();
    const id = tag.match(/aria-describedby="([^"]+)"/)?.[1]!;
    const element = MEMORIES.match(new RegExp(`<[^>]*id="${id}"[\\s\\S]{0,200}?</[^>]+>`))?.[0] ?? "";
    expect(element).toMatch(/打开详情|查看详情/);
    expect(element, "描述里不该有 memory_id（机器键不占读屏主位）").not.toContain("memory_id");
  });

  it("checkbox 仍保留 aria-label（它没有内容，必须有名字）", () => {
    // i18n 后是 t("选择记忆 {{id}} 以便对比", { id: memory.memory_id })：
    // 仍是「选择记忆 … 以便对比」这条语义，只是走词表。
    expect(MEMORIES).toMatch(/aria-label=\{/);
    expect(MEMORIES).toMatch(/选择记忆/);
    expect(MEMORIES).toMatch(/以便对比/);
  });

  it("行主体仍可拖选文字（select-text 不回归）", () => {
    expect(desktopRowButton()).toContain("select-text");
  });

  it("移动卡片主 button 也用同一个描述（两种视口同一口径）", () => {
    const mobile = buttonTag(MEMORIES, 'className="flex min-h-11 w-full flex-col gap-1 text-left"');
    expect(mobile).toContain('aria-describedby="memory-row-hint"');
  });
});

describe("F12 桌面行与移动卡片只渲染当前断点的那一份", () => {
  it("桌面列表按 isMobile 条件渲染，不再靠 CSS 断点藏一份", () => {
    // 旧实现：<ul className="hidden md:block"> 与 <div className="space-y-2 md:hidden">
    // 两份都渲染，靠 CSS 藏掉其中一份。50 条时 DOM 里躺着 100 行，其中 50 行
    // display:none —— 实测占全部 DOM 的 43%（1853 → 1052），那 50 行各挂 2 个
    // button，翻页/筛选时布局算两遍。
    expect(MEMORIES).not.toContain("hidden md:block");
    expect(MEMORIES).not.toContain("md:hidden");
  });

  it("两个分支都由 useIsMobile 驱动", () => {
    expect(MEMORIES).toContain("useIsMobile");
    expect(MEMORIES).toContain("{!isMobile && (");
    expect(MEMORIES).toContain("{isMobile && (");
  });

  it("用已有的 useIsMobile hook，不另造一套断点判定", () => {
    // 断点必须与 Tailwind 的 md（768px）对齐：hook 用的是 max-width: 767px。
    expect(MEMORIES).toContain('from "@/lib/use-is-mobile"');
  });
});

describe("F10 移动端记忆卡带 user_id", () => {
  /** 移动卡片是 `{isMobile && (` 之后的 `.space-y-2` 容器。 */
  function mobileCardBlock(): string {
    const anchor = MEMORIES.indexOf("{isMobile && (");
    expect(anchor, "找不到移动卡片容器").toBeGreaterThan(-1);
    const end = MEMORIES.indexOf("{/* 分页器 */}", anchor);
    return MEMORIES.slice(anchor, end === -1 ? undefined : end);
  }

  it("移动卡片渲染 user_id", () => {
    expect(mobileCardBlock(), "移动端看不到这条记忆属于谁").toContain("item.user_id");
  });

  it("移动卡片与桌面行都带 user_id（同一事实两种视口都可见）", () => {
    expect(MEMORIES).toContain("memory.user_id");
    expect(mobileCardBlock()).toContain("item.user_id");
  });

  it("移动卡片的 user_id 用等宽字体（与桌面行一致）", () => {
    const block = mobileCardBlock();
    const line = block.split("\n").find((l) => l.includes("item.user_id")) ?? "";
    expect(line).toMatch(/font-mono/);
  });
});

describe("F11 数据旁白用中文", () => {
  it("StaleIndicator 的时间词是中文（不再是 just now / Xs ago）", () => {
    expect(STALE).not.toMatch(/"just now"|"ago"|`\$\{seconds\}s ago`/);
    expect(STALE).toMatch(/刚刚|秒前|分钟前|小时前|天前/);
  });

  it("StaleIndicator 的默认 prefix 是中文", () => {
    expect(STALE).toMatch(/prefix = "更新于"/);
  });

  it("调用点不再传英文 prefix", () => {
    for (const file of ["src/pages/overview.tsx", "src/pages/tasks.tsx", "src/pages/audit.tsx"]) {
      const source = code(file);
      expect(source, `${file} 仍传英文 prefix`).not.toMatch(/prefix="(last sync|updated)"/);
    }
  });

  it("overview 的 pulse suffix 是中文", () => {
    for (const english of ['"needs attention"', '"all clear"', '"% used"', '"stable"']) {
      expect(OVERVIEW, `仍有英文 suffix ${english}`).not.toContain(english);
    }
  });

  it("overview 的倒计时文案是中文", () => {
    expect(OVERVIEW).not.toContain("next refresh");
  });

  it("memories 的召回文案是中文", () => {
    expect(MEMORIES).not.toMatch(/>\s*recalled\s*</);
    expect(MEMORIES).not.toContain('"never"');
  });

  it("记忆行的 MEMORY · 标签仍保留（纯拉丁标签用 label-latin，是既定设计）", () => {
    // section-label 的注释明确：中英混排标签不加字距，纯拉丁标签才用 label-latin。
    // 标签是「字段名」，旁白才是「数据」—— 只改旁白。
    expect(MEMORIES).toContain("MEMORY ·");
  });
});

describe("F13 Sparkline 填充色与描边同源", () => {
  it("svg 上有把 currentColor 设成描边色的类", () => {
    // 渐变用 stopColor="currentColor"，所以 svg 的 color 必须跟描边走。
    expect(SPARKLINE).toMatch(/strokeClass[\s\S]{0,200}replace\(/);
  });

  it("currentColor 由 strokeClass 推导（stroke-X -> text-X）", () => {
    expect(SPARKLINE).toMatch(/\^stroke-|\/\\^stroke-\//);
    expect(SPARKLINE).toMatch(/text-/);
  });

  it("渐变仍用 currentColor（不改成硬编码色）", () => {
    expect(SPARKLINE).toContain('stopColor="currentColor"');
  });

  it("默认描边仍是 stroke-foreground-emphasis（不回归）", () => {
    expect(SPARKLINE).toContain('strokeClass = "stroke-foreground-emphasis"');
  });
});

describe("F15 FAILED 指标的语义色自洽", () => {
  it("pulse 的 tone 不再声明 warning 却在渲染时用 text-error", () => {
    // 要么 tone 用 error（渲染 text-error），要么渲染用 text-warning（tone warning）。
    // 不允许声明与渲染不一致。
    const declaresWarning = /tone:\s*failed > 0 \? \("warning" as const\)/.test(OVERVIEW);
    const rendersError = /pulse\.tone === "warning" \? "text-error"/.test(OVERVIEW);
    expect(
      declaresWarning && rendersError,
      "声明 warning 却渲染 error —— 同一状态两种色",
    ).toBe(false);
  });

  it("FAILED 的 tone 与渲染色一致（都走 error）", () => {
    expect(OVERVIEW).toMatch(/tone:\s*failed > 0 \? \("error" as const\)/);
    expect(OVERVIEW).toMatch(/pulse\.tone === "error" \? "text-error"/);
  });

  it("Sparkline 的描边判断与 tone 一致", () => {
    expect(OVERVIEW).toMatch(/pulse\.tone === "error" \? "stroke-error"/);
  });

  it("tone 的联合类型包含 error", () => {
    // pulses 数组里 RUNNING / L3 QUEUE / UPTIME 用 neutral，FAILED 用 error。
    expect(OVERVIEW).toMatch(/tone:\s*"neutral" as const/);
  });
});

describe("H1 与侧栏导航同名（F16）", () => {
  const LAYOUT = src("src/components/layout.tsx");

  /** 侧栏里每条导航的 to / label。 */
  const navItems = [...LAYOUT.matchAll(/\{\s*to:\s*"([^"]+)",\s*label:\s*"([^"]+)"/g)].map(
    ([, to, label]) => ({ to: to!, label: label! }),
  );

  it("侧栏解析出 8 条导航", () => {
    // 2026-12-31：新增「记忆图谱」(/graph) —— 7 → 8 条。
    expect(navItems).toHaveLength(8);
  });

  it("每个页面的 PageHeader title 等于对应侧栏 label", () => {
    for (const { to, label } of navItems) {
      const file = to === "/" ? "src/pages/overview.tsx" : `src/pages${to}.tsx`;
      const source = src(file);
      const titles = [...source.matchAll(/<PageHeader[\s\S]{0,80}?title="([^"]+)"/g)].map(([, t]) => t!);
      expect(titles.length, `${file} 找不到 PageHeader title`).toBeGreaterThan(0);
      for (const title of titles) {
        expect(title, `${file} 的 H1 应与侧栏「${label}」同名`).toBe(label);
      }
    }
  });

  it("H1 不带拉丁大写前缀（36px 下拉丁字母视觉重量压过汉字）", () => {
    for (const { to } of navItems) {
      const file = to === "/" ? "src/pages/overview.tsx" : `src/pages${to}.tsx`;
      const titles = [...src(file).matchAll(/<PageHeader[\s\S]{0,80}?title="([^"]+)"/g)].map(([, t]) => t!);
      for (const title of titles) {
        expect(title, `${file} 的 H1 不应有拉丁前缀`).not.toMatch(/[A-Z]{2,}/);
      }
    }
  });
});

describe("document.title 与侧栏 label 同名（F17）", () => {
  const LAYOUT = src("src/components/layout.tsx");
  const navItems = [...LAYOUT.matchAll(/\{\s*to:\s*"([^"]+)",\s*label:\s*"([^"]+)"/g)].map(
    ([, to, label]) => ({ to: to!, label: label! }),
  );

  it("每页 useDocumentTitle 的入参等于侧栏 label", () => {
    for (const { to, label } of navItems) {
      const file = to === "/" ? "src/pages/overview.tsx" : `src/pages${to}.tsx`;
      const source = src(file);
      const titles = [...source.matchAll(/useDocumentTitle\("([^"]+)"\)/g)].map(([, t]) => t!);
      expect(titles.length, `${file} 找不到 useDocumentTitle`).toBeGreaterThan(0);
      for (const title of titles) {
        // 实测漂移：H1 改「治理操作」后 govern.tsx 仍写「治理操作台」，浏览器标签与
        // 页内标题叫同一个页面两个名字。
        expect(title, `${file} 的 document.title 应与侧栏「${label}」同名`).toBe(label);
      }
    }
  });
});

describe("Radix 弹层都有 aria-modal（F18）", () => {
  it("sheet / dialog 的 Content 都设 aria-modal=\"true\"", () => {
    // Radix 1.1.23 的 Content 只设 role="dialog" / aria-labelledby / data-state，不设
    // aria-modal（实测 alertdialog / sheet / dialog 三处都为 null）；不设它时读屏不知道
    // 「模态」语义，加上背景 #root 未被 hideOthers 遮蔽（实测 rootAriaHidden=null），
    // 读屏会读穿到弹层后面。手写的 onboarding-dialog.tsx 显式写了，Radix 三处补齐。
    for (const file of ["src/components/ui/sheet.tsx", "src/components/ui/dialog.tsx"]) {
      expect(src(file), `${file} 缺 aria-modal`).toContain('aria-modal="true"');
    }
  });

  it("AlertDialog 自己的 Content 也带 aria-modal", () => {
    // alert-dialog.tsx 用 AlertDialogPrimitive.Content（不是 DialogContent 包装），
    // 必须自己设。它是不可逆删除的确认弹层，读屏不能读穿背景。
    expect(src("src/components/ui/alert-dialog.tsx")).toContain('aria-modal="true"');
  });
});

describe("FormField 有 error 槽（F19）", () => {
  const GOVERN_PARTS = src("src/components/govern-parts.tsx");

  it("FormField 接受 error 并渲染在控件下方", () => {
    // DESIGN.md：「Inputs — label 在上、error 在下」。旧实现只有 hint，复述确认填错时
    // 实测 aria-invalid=null、无错误文案、submit 无 title —— 用户不知道为什么点不动。
    expect(GOVERN_PARTS).toContain("error?: string");
    expect(GOVERN_PARTS).toMatch(/<p\s+id=\{`\$\{htmlFor\}-error`\}/);
    expect(GOVERN_PARTS).toContain('role="alert"');
  });

  it("错误态接 aria-invalid 与 aria-describedby", () => {
    // 由 pages/govern.tsx 的调用方接线。
    expect(src("src/pages/govern.tsx")).toMatch(/aria-invalid=\{mismatch/);
    expect(src("src/pages/govern.tsx")).toMatch(/aria-describedby=\{mismatch \? "del-confirm-error"/);
  });
});
