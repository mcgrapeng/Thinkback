/** 静态 SVG 资源必须能被严格 XML 解析器解析（GitHub README 渲染回归）。
 *
 * 事故：assets/hero.svg 的注释里写了 `--brand-t0..t4`。XML 规范规定注释内容
 * **不得包含 `--`**，浏览器（宽容解析器）照样画得出来，本地预览也是好的；
 * 但 GitHub 渲染 README 里的 <img src="assets/hero.svg"> 用的是严格解析器，
 * 整张图解析失败 —— README 首屏 logo 直接变成破图。assets/social-preview.svg
 * 同一句注释、同一个问题。
 *
 * 所以这里用真的 XML 解析器（jsdom 的 DOMParser，`image/svg+xml` 走严格模式）
 * 解析每一份静态 SVG 与 index.html 里的两个 data-URI，而不是 grep 字面量：
 * 解析器能抓到的远不止 `--`（未闭合标签、非法属性、坏实体…）。
 */
import { readFileSync, readdirSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const REPO_ROOT = path.resolve(process.cwd(), "..");
const ASSETS_DIR = path.join(REPO_ROOT, "assets");

/** SVG 字符串是否良构；返回解析错误的文本（良构时为 null）。 */
function xmlError(svg: string): string | null {
  const doc = new DOMParser().parseFromString(svg, "image/svg+xml");
  const err = doc.querySelector("parsererror");
  if (!err) return null;
  // jsdom 把错误细节放在 parsererror 内（或直接是文本）
  return (err.textContent ?? "parsererror").trim().split("\n")[0];
}

describe("静态 SVG 资源通过严格 XML 解析", () => {
  const svgFiles = readdirSync(ASSETS_DIR).filter((f) => f.endsWith(".svg"));

  it("assets/ 下至少有 hero 明暗两套 + social-preview（防止 glob 失效变成空跑）", () => {
    expect(svgFiles).toContain("hero-light.svg");
    expect(svgFiles).toContain("hero-dark.svg");
    expect(svgFiles).toContain("social-preview.svg");
  });

  for (const file of svgFiles) {
    it(`assets/${file} 良构`, () => {
      const svg = readFileSync(path.join(ASSETS_DIR, file), "utf8");
      expect(xmlError(svg), `assets/${file} 不是良构 XML`).toBeNull();
    });
  }

  it("README 引用的每份本地 SVG 都能解析（首屏 logo 的回归点）", () => {
    for (const readme of ["README.md", "README.zh-CN.md"]) {
      const text = readFileSync(path.join(REPO_ROOT, readme), "utf8");
      // 首屏 logo 走 <picture> 明暗切换，所以要同时扫 <img src> 和 <source srcset>
      const refs = [
        ...[...text.matchAll(/<img\s+src="(assets\/[^"]+\.svg)"/g)].map((m) => m[1]),
        ...[...text.matchAll(/<source[^>]*srcset="(assets\/[^"]+\.svg)"/g)].map((m) => m[1]),
      ];
      expect(refs.length, `${readme} 里找不到本地 SVG 引用`).toBeGreaterThan(0);
      for (const rel of refs) {
        const svg = readFileSync(path.join(REPO_ROOT, rel), "utf8");
        expect(xmlError(svg), `${readme} 引用的 ${rel} 不是良构 XML`).toBeNull();
      }
    }
  });

  it("README 首屏 logo 走 <picture> 明暗切换，两套资源都在", () => {
    for (const readme of ["README.md", "README.zh-CN.md"]) {
      const text = readFileSync(path.join(REPO_ROOT, readme), "utf8");
      expect(text, `${readme} 的首屏 logo 应该有 <picture>`).toContain("<picture>");
      expect(text, `${readme} 应引用明色 hero`).toContain("assets/hero-light.svg");
      expect(text, `${readme} 应引用暗色 hero`).toContain("assets/hero-dark.svg");
    }
  });

  it("index.html 的两个 data:image/svg+xml 图标良构", () => {
    const html = readFileSync(path.join(process.cwd(), "index.html"), "utf8");
    const uris = [...html.matchAll(/href="data:image\/svg\+xml,([^"]+)"/g)].map((m) => m[1]);
    expect(uris.length, "找不到 data-URI 图标").toBe(2);
    for (const uri of uris) {
      const svg = decodeURIComponent(uri).replace(/&amp;/g, "&");
      expect(xmlError(svg), "data-URI 图标不是良构 XML").toBeNull();
    }
  });

  it("XML 注释里没有双连字符（这条的根因，报错信息直指原因）", () => {
    // 解析器只说「not well-formed」，不指出 `--` 是元凶；这条把原因写进断言消息，
    // 下一个人不用再查一遍 XML 规范。
    for (const file of svgFiles) {
      const svg = readFileSync(path.join(ASSETS_DIR, file), "utf8");
      const comments = [...svg.matchAll(/<!--([\s\S]*?)-->/g)].map((m) => m[1]);
      const offenders = comments.filter((c) => c.includes("--"));
      expect(offenders, `assets/${file} 的注释里出现 '--'（XML 禁止），会被严格解析器拒绝`).toEqual(
        [],
      );
    }
  });
});
