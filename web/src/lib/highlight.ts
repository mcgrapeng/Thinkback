/** 把原文切成「文本段 + 命中段」序列；UI 层再把段映射成 span/mark。
 *  独立成纯函数是为了可单测。详见 ./highlight.check.ts。 */

export type Segment = { kind: "text"; value: string } | { kind: "match"; value: string };

/** 最长公共连续段（中文无分词，靠公共子串定位命中片段）。
 *  朴素双层 + 早停：best 越长，剩余 i/j 越不可能超过，break 省掉尾部对比。
 *  最坏仍 O(m·n) 但常数极小；200 字 × 2k 字约 4 万次（vs 朴素 ~4 千万）。 */
export function longestCommonSpan(a: string, b: string): string {
  let best = "";
  const m = a.length;
  const n = b.length;
  for (let i = 0; i < m; i++) {
    const maxA = m - i;
    if (maxA <= best.length) break;
    for (let j = 0; j < n; j++) {
      const maxMatch = maxA < n - j ? maxA : n - j;
      if (maxMatch <= best.length) break;
      let k = 0;
      while (k < maxMatch && a[i + k] === b[j + k]) k++;
      if (k > best.length && /[\p{L}\p{N}]/u.test(a.slice(i, i + k))) {
        best = a.slice(i, i + k);
      }
    }
  }
  return best;
}

/**
 * 高频泛义词：不作为高亮依据。
 *
 * 旧实现把记忆文本按标点切成 ≥2 字符的词元，再拿它们去原文里找子串。
 * 中文没有空格切词，“用户”“记忆”这类泛义词在任何原文里都能命中 ——
 * 实测：记忆「用户偏好使用极简暗色主题的代码编辑器」对原文「你好，我是一个用户。
 * 今天天气不错。」→ 标出了「用户」（与记忆正文毫无关系）；记忆「这条记忆很重要」
 * 对原文「记忆是记忆，记忆啊。」→ 标出 3 个「记忆」。
 *
 * 泛义词高亮会让人以为「命中 = 相关」，而它其实什么都没说。
 */
const GENERIC_TOKENS = new Set([
  "用户",
  "记忆",
  "内容",
  "信息",
  "数据",
  "系统",
  "服务",
  "这个",
  "那个",
  "什么",
  "可以",
  "需要",
  "使用",
  "进行",
  "已经",
  "还是",
  "以及",
  "并且",
  "然后",
  "所以",
  "因为",
]);

/**
 * 判断一个词元是不是“足够具体、可以拿来当高亮依据”。
 *
 * 中文 2 字词太容易撞（“用户”会出现在“用户偏好”里，也会出现在“我是一个用户”里），
 * 所以纯分词来源的词元至少要 3 个字符。
 */
function isSpecificToken(token: string): boolean {
  if (token.length >= 3) return true;
  // 纯数字 / 英文短标识（"123"、"DB"）是有意义的，改名保留
  if (/^[\dA-Za-z]+$/.test(token)) return true;
  return false;
}

/** 在原文中按记忆词元 + 中英公共子串（≥2 字符）切片。exec 迭代而非 split+match：
 *  split-with-capture 会把命中片段塞进 parts，导致前后两份相同内容、且 marks 错位。 */
export function findHighlightSegments(content: string, memoryText: string): Segment[] {
  if (content.length === 0) return [{ kind: "text", value: "" }];

  // 最长公共子串：它**确实**出现在两边（是这条记忆与这段原文的真实关联），
  // 所以只要 ≥2 字符就保留，不受下面分词规则的限制。
  const span = longestCommonSpan(memoryText, content);

  const tokens = new Set(
    memoryText
      .split(/[\s,.;:!?，。；：！？、]+/)
      .filter((token) => token.length >= 2)
      .filter((token) => !GENERIC_TOKENS.has(token))
      .filter(isSpecificToken),
  );
  if (span.length >= 2 && !GENERIC_TOKENS.has(span)) tokens.add(span);

  const list = Array.from(tokens).slice(0, 8);
  if (list.length === 0) return [{ kind: "text", value: content }];

  const pattern = new RegExp(
    list.map((token) => token.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|"),
    "g",
  );

  const out: Segment[] = [];
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(content)) !== null) {
    if (match.index > lastIndex) {
      out.push({ kind: "text", value: content.slice(lastIndex, match.index) });
    }
    out.push({ kind: "match", value: match[0] });
    lastIndex = pattern.lastIndex;
    if (match.index === pattern.lastIndex) pattern.lastIndex++;
  }
  if (lastIndex < content.length) {
    out.push({ kind: "text", value: content.slice(lastIndex) });
  }
  return out;
}
