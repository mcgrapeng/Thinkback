/** 对话框居中不能双重位移（F1）回归。
 *
 * 根因：`DialogContent` / `AlertDialogContent` 的类名带 `-translate-x-1/2 -translate-y-1/2`
 * （Tailwind v4 走 `translate` **属性**），而 index.css 的 `@keyframes dialog-pop` 用
 * `transform: translate(-50%, -50%)`。`translate` 与 `transform` 是两个独立属性，
 * 互不覆盖 —— 两者叠加，弹层被位移两次。
 *
 * 实测（Playwright，mock dev server）：
 *   命令面板 translate="-50% -50%" + transform="matrix(1,0,0,1,-280,-208)" 同时生效
 *     1440px: x=160  应居中 440  → 偏左 280px
 *      768px: x=-176 可见 384/560 → 左侧裁掉 176px
 *      390px: x=-195 可见 195/390 → 一半不可见
 *   AlertDialog 1440px: x=208 应居中 464 → 偏左 256px
 *
 * index.css 旧注释写着「keyframe 里必须保留这个位移，否则弹层会跳到左上角」——
 * 判断反了。居中只该由一处承担。
 *
 * 修法：类名保留 `-translate-x/y-1/2`（`translate` 属性在动画之外也生效，关闭后仍居中），
 * keyframes 只做 `scale` + `opacity`（不再含位移）。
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

/** 剥掉注释后的 CSS：注释里会复述旧实现的写法（那不是代码里还有）。 */
const CSS = src("src/index.css").replace(/\/\*[\s\S]*?\*\//g, "");
const DIALOG = code("src/components/ui/dialog.tsx");
const ALERT_DIALOG = code("src/components/ui/alert-dialog.tsx");

/** 取出 `@keyframes dialog-pop { ... }` 的声明体。 */
function dialogPopKeyframes(): string {
  const start = CSS.indexOf("@keyframes dialog-pop");
  expect(start, "缺少 @keyframes dialog-pop").toBeGreaterThan(-1);
  const open = CSS.indexOf("{", start);
  let depth = 0;
  for (let i = open; i < CSS.length; i++) {
    if (CSS[i] === "{") depth++;
    else if (CSS[i] === "}") {
      depth--;
      if (depth === 0) return CSS.slice(open + 1, i);
    }
  }
  throw new Error("@keyframes dialog-pop 没有闭合");
}

describe("dialog-pop keyframes 不含位移（F1）", () => {
  const keyframes = dialogPopKeyframes();

  it("keyframes 里没有 translate()（与类名上的 translate 属性叠加会双重位移）", () => {
    expect(keyframes).not.toMatch(/translate\(/);
  });

  it("keyframes 只做 scale 与 opacity", () => {
    expect(keyframes).toMatch(/scale\(/);
    expect(keyframes).toMatch(/opacity/);
  });

  it("transform 的所有取值都不带位移百分比", () => {
    for (const match of keyframes.matchAll(/transform:\s*([^;]+);/g)) {
      expect(match[1]!, `transform 不应含位移: ${match[1]}`).not.toMatch(/translate|-50%/);
    }
  });
});

describe("弹层居中只由类名承担（F1）", () => {
  for (const [name, source] of [
    ["dialog", DIALOG],
    ["alert-dialog", ALERT_DIALOG],
  ] as const) {
    it(`${name} 的 Content 保留 -translate-x-1/2 -translate-y-1/2（translate 属性）`, () => {
      const content = source.match(/fixed left-1\/2 top-1\/2[^"]*/)?.[0] ?? "";
      expect(content, `${name} 找不到居中类名`).not.toBe("");
      expect(content).toContain("-translate-x-1/2");
      expect(content).toContain("-translate-y-1/2");
    });

    it(`${name} 的 Content 仍挂 dialog-pop（入场动画不丢）`, () => {
      expect(source).toContain("dialog-pop");
    });
  }
});

describe("没有第二个弹层 keyframes 引入位移（F1）", () => {
  it("CSS 里没有其他 keyframes 同时含 translate(-50%", () => {
    const withoutDialogPop = CSS.replace(dialogPopKeyframes(), "");
    expect(withoutDialogPop).not.toMatch(/translate\(\s*-50%/);
  });
});
