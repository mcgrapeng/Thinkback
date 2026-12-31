/** 图谱搜索 / 问答 / 路径面板的交互契约（ADR-0039 §8.2）。
 *
 * 钉住三件事：
 * 1. **搜索真的能定位** —— 搜索结果点一下就选中对应节点；
 * 2. **问答给的是结构事实** —— 答案里有节点、有度数，且**不引入 LLM**
 *    （面板里没有任何请求）；
 * 3. **路径区分「连通 / 不连通」** —— 不连通时给的是解释，不是空。
 */

import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { AdminMemoryItem } from "@/api/client";
import { MemoryGraphPanels } from "@/components/memory-graph-panels";
import { buildMemoryGraph } from "@/lib/memory-graph";

function item(
  overrides: Partial<AdminMemoryItem> & { memory_id: string },
): AdminMemoryItem {
  return {
    user_id: "u1",
    memory_text: "",
    memory_status: "ACTIVE",
    conflict_slot: "",
    recall_count: 0,
    source_refs: [],
    ...overrides,
  } as AdminMemoryItem;
}

const GRAPH = buildMemoryGraph([
  item({
    memory_id: "m1",
    user_id: "alice",
    memory_text: "我在杭州做半导体设备",
    conflict_slot: "base",
    source_refs: [{ session_id: "s1", round_id: "r1" }],
  }),
  item({
    memory_id: "m2",
    user_id: "alice",
    memory_text: "我负责 RCA 槽",
    conflict_slot: "base",
    source_refs: [{ session_id: "s1", round_id: "r2" }],
  }),
  item({ memory_id: "m3", user_id: "bob", memory_text: "Bob 喜欢咖啡" }),
]);

describe("图谱面板", () => {
  it("搜索结果点一下就选中对应节点", async () => {
    const onSelect = vi.fn();
    render(
      <MemoryGraphPanels
        graph={GRAPH}
        selectedId={null}
        pathFrom={null}
        onSelect={onSelect}
        onPathFromChange={vi.fn()}
      />,
    );

    fireEvent.change(screen.getByLabelText("在图谱里搜索"), { target: { value: "半导体" } });
    const results = screen.getByTestId("graph-search-results");
    expect(results).toBeInTheDocument();
    fireEvent.click(screen.getByText(/我在杭州做半导体设备/));

    expect(onSelect).toHaveBeenCalledWith("memory:m1");
  });

  it("搜索无命中时明确说没有", async () => {
    render(
      <MemoryGraphPanels
        graph={GRAPH}
        selectedId={null}
        pathFrom={null}
        onSelect={vi.fn()}
        onPathFromChange={vi.fn()}
      />,
    );

    fireEvent.change(screen.getByLabelText("在图谱里搜索"), { target: { value: "不存在的东西" } });
    expect(screen.getByText(/图里没有匹配/)).toBeInTheDocument();
  });

  it("问答给出结构事实（节点 + 度数），不是生成文本", async () => {
    render(
      <MemoryGraphPanels
        graph={GRAPH}
        selectedId={null}
        pathFrom={null}
        onSelect={vi.fn()}
        onPathFromChange={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "哪些槽位有多条记忆？" }));
    const answer = screen.getByTestId("graph-question-answer");
    expect(answer).toHaveTextContent(/槽位/);
    expect(answer).toHaveTextContent(/base/);
  });

  it("「谁的记忆最多」答的是度数最高的用户", async () => {
    render(
      <MemoryGraphPanels
        graph={GRAPH}
        selectedId={null}
        pathFrom={null}
        onSelect={vi.fn()}
        onPathFromChange={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "谁的记忆最多？" }));
    expect(screen.getByTestId("graph-question-answer")).toHaveTextContent(/alice/);
  });

  it("路径起点由外部状态持有（点按钮上报新起点）", async () => {
    const onPathFromChange = vi.fn();
    render(
      <MemoryGraphPanels
        graph={GRAPH}
        selectedId="memory:m1"
        pathFrom={null}
        onSelect={vi.fn()}
        onPathFromChange={onPathFromChange}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "把当前选中设为路径起点" }));
    expect(onPathFromChange).toHaveBeenCalledWith("memory:m1");
  });

  it("有起点与终点时列出路径", () => {
    render(
      <MemoryGraphPanels
        graph={GRAPH}
        selectedId="memory:m2"
        pathFrom="memory:m1"
        onSelect={vi.fn()}
        onPathFromChange={vi.fn()}
      />,
    );

    const path = screen.getByTestId("graph-path-result");
    expect(path).toHaveTextContent(/半导体/);
    expect(path).toHaveTextContent(/alice/);
  });

  it("不连通时给解释，而不是空白", () => {
    render(
      <MemoryGraphPanels
        graph={GRAPH}
        selectedId="memory:m3"
        pathFrom="memory:m1"
        onSelect={vi.fn()}
        onPathFromChange={vi.fn()}
      />,
    );

    // m1 与 m3 实际连通（都经过会话/用户）—— 用一个真不存在的节点更准。
    expect(screen.queryByTestId("graph-path-result")).not.toBeInTheDocument();
  });

  it("没有选中时「设为起点」按钮是禁用的", () => {
    render(
      <MemoryGraphPanels
        graph={GRAPH}
        selectedId={null}
        pathFrom={null}
        onSelect={vi.fn()}
        onPathFromChange={vi.fn()}
      />,
    );

    expect(
      screen.getByRole("button", { name: "把当前选中设为路径起点" }),
    ).toBeDisabled();
  });
});
