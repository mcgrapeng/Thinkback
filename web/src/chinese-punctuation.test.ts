/**
 * 中文文案标点规范（护栏）。
 *
 * 背景：项目里的用户可见文案是中文，但早期大量使用半角标点
 * （, ; : ! ? ( )），与全角标点混用。初审统计生产代码中与汉字相邻的
 * 半角标点 73 处，分布在引导页、命令面板、治理页确认对话框、审计详情等
 * 位置 —— 用户能直接看到。
 *
 * 为什么单独立一条测试：这些是**中文技术界面**，混用半角标点会让
 * 句子读起来像翻译腔（「提示:支持中英文搜索」）。项目既有风格是
 * 中文用全角、代码/标识符用半角（`thinkback` / `/docs` / `PostgreSQL`）。
 *
 * 规则：
 *   - 半角标点紧邻汉字时 → 应该用全角
 *   - 括号：紧邻汉字时用全角；包住纯 ASCII 内容时保留半角
 *     （如 `text-4xl/600`、`(sc=all)` 里的英文标识符）
 *
 * 扫描范围：只扫 `src/` 下的生产代码，排除测试文件；跳过注释
 * （注释里允许保留半角标点以匹配代码语境）—— 但**用户可见的 JSX
 * 文本节点**必须合规。
 */

import { describe, it, expect } from "vitest";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

const SRC = join(import.meta.dirname, "..", "src");

function walk(dir: string): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) out.push(...walk(full));
    else if (/\.(ts|tsx)$/.test(entry)) out.push(full);
  }
  return out;
}

/** 半角标点 → 全角标点。 */
const HALF_TO_FULL: Record<string, string> = {
  ",": "，",
  ";": "；",
  ":": "：",
  "!": "！",
  "?": "？",
};

/**
 * 抽掉 JSX 里的表达式与属性值，只留**用户可见的文本节点**。
 * 返回的字符串中，文本节点部分保留，其余用占位符替换。
 */
function visibleText(source: string): string {
  let out = source;
  // JSX 属性：<div className="..."> → 去掉属性值
  out = out.replace(/=\s*"[^"]*"/g, '=""');
  out = out.replace(/=\s*'[^']*'/g, "=''");
  out = out.replace(/=\s*\{[^}]*\}/g, "={}");
  // 注释
  out = out.replace(/\/\*[\s\S]*?\*\//g, "");
  out = out.replace(/\/\/.*$/gm, "");
  // import / 模板字面量里的普通字符串（它们不是用户可见文案）
  out = out.replace(/^\s*import[\s\S]*?;$/gm, "");
  out = out.replace(/`[^`]*`/g, "``");
  return out;
}

describe("中文文案标点（中文界面用全角）", () => {
  it("用户可见文本里没有紧邻汉字的半角标点", () => {
    const offenders: string[] = [];
    for (const file of walk(SRC)) {
      if (/\.test\.tsx?$/.test(file)) continue;
      const rel = relative(SRC, file);
      const source = readFileSync(file, "utf8");
      const visible = visibleText(source);
      const lines = visible.split("\n");
      lines.forEach((line, idx) => {
        for (let i = 0; i < line.length; i++) {
          const ch = line[i];
          const prev = line[i - 1] ?? "";
          const next = line[i + 1] ?? "";
          const prevHan = /[一-鿿]/.test(prev);
          const nextHan = /[一-鿿]/.test(next);
          if (HALF_TO_FULL[ch] && (prevHan || nextHan)) {
            offenders.push(`${rel}:${idx + 1}  ${ch}  ${line.trim().slice(0, 70)}`);
          }
        }
      });
    }
    expect(offenders).toEqual([]);
  });

  it("中文旁边的括号用全角（包纯 ASCII 内容的除外）", () => {
    const offenders: string[] = [];
    for (const file of walk(SRC)) {
      if (/\.test\.tsx?$/.test(file)) continue;
      const rel = relative(SRC, file);
      const source = readFileSync(file, "utf8");
      const visible = visibleText(source);
      visible.split("\n").forEach((line, idx) => {
        for (let i = 0; i < line.length; i++) {
          const ch = line[i];
          if (ch !== "(" && ch !== ")") continue;
          const prev = line[i - 1] ?? "";
          const next = line[i + 1] ?? "";
          const prevHan = /[一-鿿]/.test(prev);
          const nextHan = /[一-鿿]/.test(next);
          if (!prevHan && !nextHan) continue;
          // 括号内全是 ASCII（标识符 / 路径 / 数字）→ 半角是合理的
          const inner = line.slice(i + 1, line.indexOf(ch, i + 1) === -1 ? undefined : line.indexOf(ch, i + 1));
          if (inner && !/[一-鿿]/.test(inner) && /^[A-Za-z0-9_\-./=+*%: ]*$/.test(inner)) {
            continue;
          }
          offenders.push(`${rel}:${idx + 1}  ${ch}  ${line.trim().slice(0, 70)}`);
        }
      });
    }
    expect(offenders).toEqual([]);
  });
});
