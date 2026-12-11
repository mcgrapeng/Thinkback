/** 列表项结构（无障碍）回归。
 *
 * 实测踩过的两个坑：
 *
 * 1. 旧实现是 `<li tabIndex={0} onClick>` 但**无 role** —— 读屏当普通 listitem
 *    播报，键盘能聚焦却不知道它可激活。
 *
 * 2. 改成 `<li role="button">` 后 axe 报两条 serious（make test-e2e 红）：
 *      - `list`：<ul> 的直接子元素不允许 role=button；
 *      - `nested-interactive`：可交互控件不能嵌套（行内还有 checkbox）。
 *    所以 <li> 必须是纯列表项：可点击区域由内部的真 <button> 承担，
 *    checkbox 与它是**兄弟**而不是后代。
 *
 * 3. 行主体改成 <button> 后，<button> 的 UA 默认 `user-select: none` 会把
 *    「拖选记忆正文去复制」弄丢 —— 需要显式 select-text。
 */
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const MEMORIES = readFileSync(path.resolve(process.cwd(), "src/pages/memories.tsx"), "utf8")
  .replace(/\/\*[\s\S]*?\*\//g, "")
  .replace(/^\s*\/\/.*$/gm, "");

/** 抽出带 data-list-item 的那个 <li> 开标签（到第一个 `>` 为止）。
 *
 * 不用大正则：<li> 的属性里含 JSX 表达式（`{...{ [LIST_ITEM_ATTR]: "true" }}`），
 * 贪婪 / 懒惰匹配都容易越界。
 */
function listItemOpenTag(): string {
  const anchor = MEMORIES.indexOf("[LIST_ITEM_ATTR]");
  expect(anchor, "找不到 LIST_ITEM_ATTR").toBeGreaterThan(-1);
  const open = MEMORIES.lastIndexOf("<li", anchor);
  expect(open, "LIST_ITEM_ATTR 之前没有 <li>").toBeGreaterThan(-1);
  // 找到 <li 之后第一个「不在花括号 / 引号里」的 '>'
  let depth = 0;
  let quote: string | null = null;
  for (let i = open; i < MEMORIES.length; i++) {
    const ch = MEMORIES[i]!;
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
    else if (ch === ">" && depth === 0) return MEMORIES.slice(open, i + 1);
  }
  throw new Error("<li> 开标签没有闭合");
}

describe("记忆行：<li> 是纯列表项", () => {
  it("li 不挂 role（axe: list 要求 <ul> 直接子元素只能是 li）", () => {
    expect(listItemOpenTag()).not.toMatch(/\brole=/);
  });

  it("li 不挂 tabIndex（可聚焦的应该是行内的真 button）", () => {
    expect(listItemOpenTag()).not.toMatch(/tabIndex/);
  });

  it("li 不挂 onClick（点击由行内的真 button 承担）", () => {
    expect(listItemOpenTag()).not.toMatch(/onClick/);
  });

  it("行内有真 button 承担「打开详情」（可访问名是内容，不靠 aria-label）", () => {
    // F9：旧实现用 aria-label={`打开记忆 ${memory.memory_id}`}，它会整体覆盖内部
    // 文本 —— 读屏只读「打开记忆 mem_001」，而 button 内部有记忆正文 / 用户 /
    // scope / 状态 / 分类共 9 项。现在靠 aria-describedby 挂动作提示。
    const main = MEMORIES.match(/<button[\s\S]{0,500}?select-text[\s\S]{0,200}?>/)?.[0] ?? "";
    expect(main, "找不到行主 button").not.toBe("");
    expect(main).toMatch(/aria-describedby="memory-row-hint"/);
    expect(main, "aria-label 会吞掉记忆正文").not.toMatch(/aria-label=/);
  });

  it("checkbox 与主 button 是兄弟（不是嵌套）", () => {
    // 主 button 必须不是 checkbox 的后代：两者的可访问名各自独立，且 checkbox
    // 的开标签里不能包含 select-text（那是主 button 的标记）。
    const checkbox = MEMORIES.match(/<button[\s\S]{0,500}?role="checkbox"[\s\S]{0,600}?>/)?.[0] ?? "";
    expect(checkbox, "找不到 checkbox").not.toBe("");
    expect(checkbox).not.toContain("select-text");
    expect(checkbox).not.toContain("memory-row-hint");
  });
});

describe("行主体可拖选文字", () => {
  it("主 button 带 select-text（<button> 默认 user-select: none）", () => {
    const main = MEMORIES.match(/<button[\s\S]{0,500}?select-text[\s\S]{0,200}?>/)?.[0] ?? "";
    expect(main, "找不到主 button").not.toBe("");
    expect(main).toContain("select-text");
  });

  it("点击前判拖选（拖选不是「打开详情」）", () => {
    expect(MEMORIES).toContain("shouldOpenOnClick");
  });
});

describe("行内控件的键盘归属", () => {
  it("不再有 <li onKeyDown>（Enter / Space 由真 button 原生激活）", () => {
    expect(MEMORIES).not.toMatch(/onRowKeyDown/);
  });
});
