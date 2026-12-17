import { describe, expect, it } from "vitest";

import { findHighlightSegments, longestCommonSpan } from "./highlight";

function joinSegments(segments: { value: string }[]): string {
  return segments.map((segment) => segment.value).join("");
}

describe("longestCommonSpan", () => {
  it("返回中英混合最长公共连续段", () => {
    expect(longestCommonSpan("我叫阿鹏，住在沈阳", "用户叫阿鹏")).toBe("叫阿鹏");
    expect(longestCommonSpan("hello world", "say hello")).toBe("hello");
  });

  it("无公共片段返回空串", () => {
    expect(longestCommonSpan("abc", "xyz")).toBe("");
  });
});

describe("findHighlightSegments", () => {
  it("单命中：match 夹在 text 段之间且文本拼接完整", () => {
    const segments = findHighlightSegments("我不喜欢被催睡觉", "催睡觉不好");
    expect(joinSegments(segments)).toBe("我不喜欢被催睡觉");
    expect(segments.some((segment) => segment.kind === "match")).toBe(true);
  });

  it("命中文本不重复（split-with-capture 回归）", () => {
    const content = "催睡觉催睡觉";
    const segments = findHighlightSegments(content, "催睡觉");
    expect(joinSegments(segments)).toBe(content);
  });

  it("零匹配返回单个 text 段", () => {
    const segments = findHighlightSegments("完全无关的内容", "xyz");
    expect(segments).toEqual([{ kind: "text", value: "完全无关的内容" }]);
  });

  it("空原文返回空 text 段", () => {
    expect(findHighlightSegments("", "记忆")).toEqual([{ kind: "text", value: "" }]);
  });

  it("高频泛义词不产生高亮（中文 2 字词太容易撞）", () => {
    // 实测旧实现：记忆「用户偏好使用极简暗色主题的代码编辑器」对原文
    // 「你好，我是一个用户。」→ 标出「用户」；记忆「这条记忆很重要」对原文
    // 「记忆是记忆，记忆啊。」→ 标出 3 个「记忆」。这些命中与记忆正文无关，
    // 会让人误以为「命中 = 相关」。
    const a = findHighlightSegments("你好，我是一个用户。", "用户偏好使用极简暗色主题的代码编辑器");
    expect(a.filter((s) => s.kind === "match")).toEqual([]);
    expect(joinSegments(a)).toBe("你好，我是一个用户。");

    const b = findHighlightSegments("记忆是记忆，记忆啊。", "这条记忆很重要");
    expect(b.filter((s) => s.kind === "match")).toEqual([]);
    expect(joinSegments(b)).toBe("记忆是记忆，记忆啊。");
  });

  it("具体词元仍然高亮（回归：别把高亮全灭了）", () => {
    const segs = findHighlightSegments("用户喜欢吃苹果和香蕉", "苹果");
    expect(segs.some((s) => s.kind === "match")).toBe(true);
    expect(segs.find((s) => s.kind === "match")?.value).toBe("苹果");
  });

  it("公共子串来源的短词仍高亮（两边确实都出现）", () => {
    // “催睡觉” 在记忆与原文里都出现，是真实关联，不该被泛化规则误杀。
    const segs = findHighlightSegments("我不喜欢被催睡觉", "催睡觉不好");
    expect(segs.some((s) => s.kind === "match")).toBe(true);
  });
});
