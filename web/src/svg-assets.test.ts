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

  it("assets/ 下至少有 hero / social-preview 两份（防止 glob 失效变成空跑）", () => {
    expect(svgFiles).toContain("hero.svg");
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

  it("README 首屏 hero 自带深底，不靠 <picture> 切主题（否则暗色页面上字标隐形）", () => {
    // 事故：hero 做成透明底 + <picture> 明暗切换。GitHub 把 <picture> 渲染成
    // <themed-picture>，靠 JS 异步切 prefers-color-scheme —— 首屏那段 JS 还没
    // 生效时渲染的是亮色版，深色字标落在暗色页面上几乎隐形（用户报障截图）。
    // 现在的做法是 hero 自带深底卡片，与 GitHub 主题解耦，一份资源通吃明暗。
    for (const readme of ["README.md", "README.zh-CN.md"]) {
      const text = readFileSync(path.join(REPO_ROOT, readme), "utf8");
      // 只看首屏那一处：README 里的 <picture> 还有社交预览图的用法，与 hero 无关
      const heroBlock = text.slice(0, text.indexOf("</p>"));
      expect(heroBlock, `${readme} 的首屏 hero 不应该用 <picture> 切主题`).not.toContain(
        "<picture>",
      );
      expect(heroBlock, `${readme} 应引用 assets/hero.svg`).toContain("assets/hero.svg");
    }
    // hero 自身必须带底色，否则放暗色页面上还是隐形
    const hero = readFileSync(path.join(ASSETS_DIR, "hero.svg"), "utf8");
    expect(hero, "assets/hero.svg 必须自带底色矩形").toMatch(/<rect[^>]*fill=/);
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

/** 标记几何在五处之间必须同源（2026-12-19 的「回」字螺旋改版）。
 *
 * 事故：改版把标记从一份源码复制到五处 ——
 *   layout.tsx 的 MARK_LINE / MARK_CORE、index.html 的 favicon 与
 *   apple-touch-icon、assets/hero.svg、assets/social-preview.svg。
 * 五处手抄，改了一处忘了另一处，界面上就会出现「应用里是新的、README 里是旧的」
 * 或者 favicon 与 hero 形态不一致 —— 而且没有任何测试会发现。
 *
 * 不变量：**路径的命令拓扑**（M + 20 个 L + Z 的螺旋线；M + 4 个 L + Z 的核心）。
 * 坐标不能直接比 —— 五处用了两套切法（常规 / 小尺寸切法，比例本来就不同，
 * 见 DESIGN.md 的几何表），坐标不会相等；但同一条螺旋缩放后命令序列必然相同。
 * 比拓扑既能在切法调整后继续成立，又能抓住「忘改某一处」。
 */
describe("标记几何五处同源", () => {
  /** 抽掉坐标，只留路径命令序列。 */
  const topology = (d: string) => d.replace(/-?\d+\.?\d*/g, "#");

  /** 从 SVG 文本里取所有 d="..." 的路径。 */
  const pathsOf = (svg: string) => [...svg.matchAll(/d="([^"]+)"/g)].map((m) => m[1]);

  /** 螺旋线 = 命令数最多的那条（L 段 ≥ 20）；核心 = 短的那条（L 段 ≤ 5）。 */
  const splitMark = (paths: string[]) => {
    const spiral = paths.find((p) => (p.match(/L/g) ?? []).length >= 20);
    const core = paths.find((p) => (p.match(/L/g) ?? []).length <= 5);
    return { spiral, core };
  };

  const layoutSrc = readFileSync(path.join(process.cwd(), "src/components/layout.tsx"), "utf8");
  const html = readFileSync(path.join(process.cwd(), "index.html"), "utf8");

  const dataUris = [...html.matchAll(/href="data:image\/svg\+xml,([^"]+)"/g)].map((m) =>
    decodeURIComponent(m[1]).replace(/&amp;/g, "&"),
  );

  const marks: Record<string, { spiral?: string; core?: string }> = {
    "layout.tsx MARK_LINE/MARK_CORE": {
      spiral: layoutSrc.match(/const MARK_LINE =\s*"([^"]+)"/)?.[1],
      core: layoutSrc.match(/const MARK_CORE =\s*"([^"]+)"/)?.[1],
    },
    "index.html favicon": splitMark(pathsOf(dataUris[0] ?? "")),
    "index.html apple-touch-icon": splitMark(pathsOf(dataUris[1] ?? "")),
    "assets/hero.svg": splitMark(pathsOf(readFileSync(path.join(ASSETS_DIR, "hero.svg"), "utf8"))),
    "assets/social-preview.svg": splitMark(
      pathsOf(readFileSync(path.join(ASSETS_DIR, "social-preview.svg"), "utf8")),
    ),
  };

  it("五处标记都找得到（缺一处说明源码搬了家，护栏要跟着更新）", () => {
    expect(Object.keys(marks)).toHaveLength(5);
    for (const [where, mark] of Object.entries(marks)) {
      expect(mark.spiral, `${where} 找不到螺旋线路径`).toBeTruthy();
      expect(mark.core, `${where} 找不到核心路径`).toBeTruthy();
    }
  });

  it("五处的螺旋线拓扑一致", () => {
    const reference = topology(marks["layout.tsx MARK_LINE/MARK_CORE"].spiral ?? "");
    for (const [where, mark] of Object.entries(marks)) {
      expect(topology(mark.spiral ?? ""), `${where} 的螺旋线与 layout.tsx 不同源`).toBe(reference);
    }
  });

  it("五处的核心拓扑一致", () => {
    const reference = topology(marks["layout.tsx MARK_LINE/MARK_CORE"].core ?? "");
    for (const [where, mark] of Object.entries(marks)) {
      expect(topology(mark.core ?? ""), `${where} 的核心与 layout.tsx 不同源`).toBe(reference);
    }
  });

  it("螺旋线是 M + 20 段 L + Z（形状被换掉时这条会红）", () => {
    // 命令数变了 = 形态改了（五处一起改）。这条把「形态」钉成一个可断言的量，
    // 免得护栏只保证「五处一样」却放行任何一种形状。
    // 注意计数用原始路径里的 "L" 出现次数 —— topology() 把每个坐标都替成了 "#"，
    // 一条 "L3 21" 会变成两段，按它数会把命令数算多一倍。
    const spiral = marks["layout.tsx MARK_LINE/MARK_CORE"].spiral ?? "";
    expect((spiral.match(/L/g) ?? []).length, "螺旋线的 L 段数变了").toBe(20);
    expect(spiral.startsWith("M"), "螺旋线应以 M 开头").toBe(true);
    expect(spiral.endsWith("Z"), "螺旋线应以 Z 闭合").toBe(true);
  });

  /** 按墨迹包围盒归一化到 0..1 —— 去掉 viewBox 与切法的影响，只留形状。 */
  const normalized = (d: string): number[] => {
    const nums = [...d.matchAll(/-?\d+\.?\d*/g)].map((m) => Number(m[0]));
    const xs = nums.filter((_, i) => i % 2 === 0);
    const ys = nums.filter((_, i) => i % 2 === 1);
    const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    const sx = x1 - x0 || 1;
    const sy = y1 - y0 || 1;
    return [...xs.map((x) => (x - x0) / sx), ...ys.map((y) => (y - y0) / sy)];
  };

  /** 两处归一化后的最大逐点偏差。 */
  const maxDiff = (a: number[], b: number[]) =>
    Math.max(...a.map((x, i) => Math.abs(x - (b[i] ?? NaN))));

  it("同一切法内，螺旋线的归一化几何一致（抄一份到别的 viewBox 时比例不能错）", () => {
    // 拓扑一致只能保证「同一条螺旋」，抄到别的 viewBox 时**缩放比例**仍可能错
    // （把 24 盒的坐标按 32 盒等比放大却忘了切法不同）。归一化到墨迹包围盒后
    // 形状必须逐点吻合 —— 容差 0.005 覆盖源数据只有两位小数带来的舍入误差
    // （实测同源两处最大偏差 0.00034）。
    //
    // 两套切法不能混比：常规（线宽 22 / 间隙 22 / 边距 26 / 核心 28）与
    // 小尺寸（30 / 20 / 10 / 36）本就是不同的比例，见 DESIGN.md 的几何表。
    const small = ["layout.tsx MARK_LINE/MARK_CORE", "index.html favicon"];
    const large = ["index.html apple-touch-icon", "assets/hero.svg", "assets/social-preview.svg"];

    for (const group of [small, large]) {
      const base = normalized(marks[group[0]].spiral ?? "");
      for (const where of group.slice(1)) {
        const diff = maxDiff(base, normalized(marks[where].spiral ?? ""));
        expect(diff, `${where} 的螺旋线形状与 ${group[0]} 不一致（偏差 ${diff.toFixed(5)}）`).toBeLessThan(
          0.005,
        );
      }
    }
  });
});
