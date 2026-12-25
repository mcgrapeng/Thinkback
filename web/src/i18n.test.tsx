/** 国际化契约（简体中文 / English）。
 *
 * 三条硬约束：
 *   1. 英文词表的值里**不得出现汉字**（语言隔离：英文界面不能漏中文）。
 *   2. 源码里每个 `t("…")` 用到的 key 都必须在英文词表里有对应条目
 *      （漏了会让英文界面静默回退成中文 —— 这正是要防的）。
 *   3. 语言选择：显式选择写 localStorage 并同步 `<html lang>`；
 *      没有显式选择时按浏览器语言定（zh* → 中文，其余 → 英文）。
 */

import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { describe, expect, it, beforeEach } from "vitest";
import { render } from "@testing-library/react";
import { PageHeader } from "@/components/page-header";
import { StatusBadge } from "@/components/status-badge";
import { DistributionBars, MEMORY_STATUS_ORDER } from "@/components/distribution-bars";
import { Heatmap } from "@/components/heatmap";
import { QueueMeter } from "@/components/queue-meter";

const SRC = join(import.meta.dirname, "..", "src");
const EN_PATH = join(SRC, "locales", "en.ts");

const HAN = /[\u4e00-\u9fff]/;

function walk(dir: string): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) out.push(...walk(full));
    else if (/\.(ts|tsx)$/.test(entry)) out.push(full);
  }
  return out;
}

/** 剥掉注释，避免注释里的中文与示例干扰扫描。
 *
 * 不能用正则直接剥：`"/v2/memory/*"` 这类字符串里的 `/*` 会被当成注释起点，
 * 把后面整段代码吃掉（实测误报过一个不存在的 key）。按字符走一遍，认字符串
 * 引号（" ' \`）与转义。 */
function code(source: string): string {
  let out = "";
  let i = 0;
  while (i < source.length) {
    const ch = source[i]!;
    const next = source[i + 1];
    if (ch === "/" && next === "*") {
      const end = source.indexOf("*/", i + 2);
      i = end === -1 ? source.length : end + 2;
      continue;
    }
    if (ch === "/" && next === "/" && source[i - 1] !== ":") {
      const end = source.indexOf("\n", i);
      i = end === -1 ? source.length : end;
      continue;
    }
    if (ch === '"' || ch === "'" || ch === "`") {
      let j = i + 1;
      while (j < source.length) {
        if (source[j] === "\\") j += 2;
        else if (source[j] === ch) break;
        else j++;
      }
      out += source.slice(i, Math.min(j + 1, source.length));
      i = j + 1;
      continue;
    }
    out += ch;
    i++;
  }
  return out;
}

describe("英文词表里不得出现汉字", () => {
  it("en.ts 的所有译文值都是纯英文", () => {
    const source = readFileSync(EN_PATH, "utf8");
    // 只看「值」那一侧（冒号之后），key 本身是中文原文，必须允许。
    const offenders: string[] = [];
    for (const match of source.matchAll(/^\s*"((?:[^"\\]|\\.)*)"\s*:\s*("(?:[^"\\]|\\.)*")/gm)) {
      const value = match[2]!;
      if (HAN.test(value)) offenders.push(`${match[1]} → ${value}`);
    }
    expect(offenders).toEqual([]);
  });
});

describe("词表覆盖所有 t() 用到的 key", () => {
  it("每个 t(\"…\") 的 key 都在 en.ts 里", () => {
    const source = readFileSync(EN_PATH, "utf8");
    const keys = new Set(
      [...source.matchAll(/^\s*"((?:[^"\\]|\\.)*)"\s*:/gm)].map((m) => m[1]!),
    );
    const missing: string[] = [];
    for (const file of walk(SRC)) {
      if (/\.test\.tsx?$/.test(file)) continue;
      if (relative(SRC, file) === join("locales", "en.ts")) continue;
      const text = code(readFileSync(file, "utf8"));
      for (const match of text.matchAll(/\bt\(\s*(?:\n\s*)?"((?:[^"\\]|\\.)*)"/g)) {
        const key = match[1]!;
        if (!keys.has(key)) missing.push(`${relative(SRC, file)} → ${key}`);
      }
    }
    expect(missing).toEqual([]);
  });
});

describe("语言选择", () => {
  beforeEach(() => {
    window.localStorage.removeItem("thinkback-admin-locale");
  });

  it("显式选择会写回 localStorage 并同步 <html lang>", async () => {
    const { setLocale, LOCALE_STORAGE_KEY } = await import("@/lib/i18n");
    setLocale("en");
    expect(window.localStorage.getItem(LOCALE_STORAGE_KEY)).toBe("en");
    expect(document.documentElement.lang).toBe("en");
    // 其余用例固定跑中文界面（见 test/setup.ts）。
    setLocale("zh-CN");
    expect(window.localStorage.getItem(LOCALE_STORAGE_KEY)).toBe("zh-CN");
    expect(document.documentElement.lang).toBe("zh-CN");
  });

  it("切到英文后 t() 给出英文，切回中文给出中文原文", async () => {
    const { default: i18n } = await import("@/lib/i18n");
    expect(i18n.t("总览")).toBe("总览");
    await i18n.changeLanguage("en");
    expect(i18n.t("总览")).toBe("Overview");
    await i18n.changeLanguage("zh-CN");
    expect(i18n.t("总览")).toBe("总览");
  });

  it("词表没有的 key 原样返回（中文回退，不是空白）", async () => {
    const { default: i18n } = await import("@/lib/i18n");
    await i18n.changeLanguage("en");
    expect(i18n.t("这条文案没有英文译文")).toBe("这条文案没有英文译文");
    await i18n.changeLanguage("zh-CN");
  });
});

function assertNoHan(container: HTMLElement, where: string) {
  const text = container.textContent ?? "";
  const attrs = [...container.querySelectorAll("*")]
    .flatMap((el) => ["aria-label", "placeholder", "title"].map((a) => el.getAttribute(a) ?? ""))
    .join(" ");
  expect(HAN.test(text), `${where} 文本里出现汉字: ${text}`).toBe(false);
  expect(HAN.test(attrs), `${where} 属性里出现汉字: ${attrs}`).toBe(false);
}

describe("英文界面不出现汉字", () => {
  it("PageHeader / StatusBadge / 分布条 / 热力图 / 队列量表", async () => {
    const i18n = (await import("@/lib/i18n")).default;
    await i18n.changeLanguage("en");

    const header = render(
      <PageHeader title="记忆浏览器" description="本地索引多用户视图 · 点击行查看详情与来源反链" />,
    );
    expect(header.getByRole("heading", { level: 1 })).toHaveTextContent("Memory Browser");
    assertNoHan(header.container, "PageHeader");

    const badge = render(<StatusBadge status="ACTIVE" />);
    expect(badge.container).toHaveTextContent("Active");
    assertNoHan(badge.container, "StatusBadge");

    const bars = render(
      <DistributionBars
        title="记忆状态"
        description="本地索引 · 长期趋势观察对象"
        rows={MEMORY_STATUS_ORDER}
        counts={{ ACTIVE: 3, DELETED: 1 }}
      />,
    );
    assertNoHan(bars.container, "DistributionBars");

    const heat = render(<Heatmap data={[0, 1, 2]} ariaLabel="append" cellClassName="bg-success" />);
    assertNoHan(heat.container, "Heatmap");

    const meter = render(<QueueMeter pct={82} level="warning" />);
    assertNoHan(meter.container, "QueueMeter");
    expect(meter.container.querySelector('[role="meter"]')?.getAttribute("aria-valuetext")).toContain(
      "82%",
    );

    await i18n.changeLanguage("zh-CN");
    const zh = render(<StatusBadge status="ACTIVE" />);
    expect(zh.container).toHaveTextContent("有效");
  });
});
