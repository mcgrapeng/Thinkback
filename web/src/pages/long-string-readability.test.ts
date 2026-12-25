/** 配置页与审计页的「长串可读性」契约。
 *
 * 审计项「表格长串列不折行 / 窄列 min-w + 数字列 tabular-nums / 表头 sticky」
 * 原本指向 `web/src/pages/*.tsx` 里**看不到** whitespace-nowrap 的表格列。实测
 * （Playwright 390px，7 个页面）：全站只有 `/integration` 有 `<table>`，且它的
 * 三项已由 e81b498 落地并有行为回归钉着；其余页面没有表格列。
 *
 * 真正残留的缺口在**被截断的长串**上（`truncate` 类）：截断只影响视觉，DOM 里
 * 仍是全文（读屏 / 复制 / find-in-page 拿得到），但**人眼**看不到 —— 完整值必须
 * 另有入口。实测 390px：
 *   - `/config` 10 个被截断节点（字段名 5 + 值 5），focusable=false、hasTitle=false
 *     → 完整值没有任何可达入口（title 键盘 / 触屏都够不着）。
 *   - `/audit` operator 被截断（visibleW=144 / scrollW=162），focusable=false。
 *
 * 这份用例钉住两件事：
 *   1. 被截断的值 / 操作者：除 DOM 全文外，还有**键盘与触屏可达**的入口
 *      （Tooltip 触发器是可聚焦元素）。
 *   2. 数字列（配置项数）走 tabular-nums，数字等宽。
 */

import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const CONFIG = readFileSync(path.resolve(process.cwd(), "src/pages/config.tsx"), "utf8");
const AUDIT = readFileSync(path.resolve(process.cwd(), "src/pages/audit.tsx"), "utf8");

describe("配置页长串可读性契约", () => {
  it("截断的值有 Tooltip 入口，触发器是可聚焦元素（不是 span）", () => {
    // 截断阈值：max-w-[32ch] 装不下 32 字符以上的值。
    expect(CONFIG).toMatch(/const mayClip = text\.length > 32;/);
    // 触发器包的是按钮本体：TooltipTrigger asChild 传下去的必须是可聚焦元素，
    // 否则焦点永远落不到触发器上，Tooltip 只在鼠标 hover 时出现。
    expect(CONFIG).toMatch(/<TooltipTrigger asChild>\{copyButton\}<\/TooltipTrigger>/);
    // 触发器元素不能是 span（不可聚焦）。
    expect(CONFIG).not.toMatch(/<TooltipTrigger asChild>\s*<span/);
    // Tooltip 内容给出完整值。
    expect(CONFIG).toMatch(/<TooltipContent className="max-w-xs break-all">\{text\}<\/TooltipContent>/);
  });

  it("字段名不截断，完整可见（break-words 换行而非 truncate）", () => {
    // 配置项名就是这一行要读的内容：截断后人眼看不到，而加「点了没动作」
    // 的按钮会违反仓库 F14（悬停暗示可点却无动作）。
    expect(CONFIG).toMatch(/<span className="min-w-0 break-words">\{field\.name\}<\/span>/);
    expect(CONFIG).not.toMatch(/<span className="truncate" title=\{field\.name\}>/);
  });

  it("配置项数走 tabular-nums（数字列等宽）", () => {
    // i18n 后文案走 t("{{count}} 项", { count })：仍要落在同一个 tabular-nums 的
    // CardDescription 里（数字列等宽）。
    expect(CONFIG).toMatch(/<CardDescription className="tabular-nums">/);
    expect(CONFIG).toMatch(/t\("\{\{count\}\} 项", \{ count: fields\.length \}\)/);
  });
});

describe("审计页长串可读性契约", () => {
  it("被截断的操作者改为换行显示，完整可见", () => {
    // 截断只影响视觉，完整操作者却在 DOM 里 —— 人眼看不到。改成 break-all
    // 换行：完整值直接看得见，也不撑破窄列。
    expect(AUDIT).toMatch(/<span className="break-all font-mono text-foreground-emphasis">\s*\{operator\}\s*<\/span>/);
    expect(AUDIT).not.toMatch(/max-w-\[16ch\] truncate/);
  });
});
