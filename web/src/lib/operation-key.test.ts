/** 幂等键稳定性（A5）回归。
 *
 * 旧实现 `form.operation_id.trim() || \`${prefix}-${Date.now()}\``：每次点击都拿到
 * 一个新的毫秒时间戳。实测连点两次「执行删除」→ 两个不同的 operation_id，后端按
 * 「同一 operation_id 合并到同一后台任务」实现幂等，所以两次都真执行；而 UI 文案
 * 写着「相同 ID 重提会复用任务不会重复执行」。
 */
import { describe, expect, it } from "vitest";

import { nextOperationKey, operationFingerprint } from "./operation-key";

describe("operationFingerprint", () => {
  it("同样的字段得到同样的指纹（无时间戳 / 无随机量）", () => {
    const a = operationFingerprint(["u_1", "memory", "m_1"]);
    const b = operationFingerprint(["u_1", "memory", "m_1"]);
    expect(a).toBe(b);
  });

  it("任一字段变化 → 指纹变化（否则「删除 A」后「删除 B」会被合并掉）", () => {
    const a = operationFingerprint(["u_1", "memory", "m_1"]);
    expect(operationFingerprint(["u_1", "memory", "m_2"])).not.toBe(a);
    expect(operationFingerprint(["u_2", "memory", "m_1"])).not.toBe(a);
    expect(operationFingerprint(["u_1", "session", "m_1"])).not.toBe(a);
  });

  it("undefined 与空串等价（可选字段留空不应换键）", () => {
    expect(operationFingerprint(["u_1", undefined])).toBe(operationFingerprint(["u_1", ""]));
  });

  it("布尔与数字参与指纹", () => {
    expect(operationFingerprint(["u_1", true])).not.toBe(operationFingerprint(["u_1", false]));
  });
});

describe("nextOperationKey", () => {
  it("用户手填的键优先（那是显式的幂等意图）", () => {
    const { key } = nextOperationKey("my-key", "admin-del", "fp", null);
    expect(key).toBe("my-key");
  });

  it("手填键首尾空白被修剪", () => {
    const { key } = nextOperationKey("  my-key  ", "admin-del", "fp", null);
    expect(key).toBe("my-key");
  });

  it("同一份内容重复提交 → 同一个键（真正的幂等）", () => {
    const first = nextOperationKey("", "admin-del", "fp-1", null, "seed-a");
    const second = nextOperationKey("", "admin-del", "fp-1", first.state, "seed-b");
    expect(second.key).toBe(first.key);
    // 且不会再用新的 seed
    expect(second.key).not.toContain("seed-b");
  });

  it("内容变了 → 换新键", () => {
    const first = nextOperationKey("", "admin-del", "fp-1", null, "seed-a");
    const second = nextOperationKey("", "admin-del", "fp-2", first.state, "seed-b");
    expect(second.key).not.toBe(first.key);
    expect(second.key).toBe("admin-del-seed-b");
  });

  it("自动键带前缀（便于在任务列表里认出来源）", () => {
    const { key } = nextOperationKey("", "admin-del", "fp", null, "seed");
    expect(key.startsWith("admin-del-")).toBe(true);
  });

  it("连续三次提交同一份内容 → 全是同一个键", () => {
    let state = null;
    const keys: string[] = [];
    for (let i = 0; i < 3; i++) {
      const next = nextOperationKey("", "admin-upd", "same", state, `seed-${i}`);
      keys.push(next.key);
      state = next.state;
    }
    expect(new Set(keys).size).toBe(1);
  });

  it("A → B → A 三次提交：第三次不复用第一次的键（内容中间变过）", () => {
    const a1 = nextOperationKey("", "p", "A", null, "s1");
    const b = nextOperationKey("", "p", "B", a1.state, "s2");
    const a2 = nextOperationKey("", "p", "A", b.state, "s3");
    expect(a2.key).not.toBe(a1.key);
    expect(a2.key).not.toBe(b.key);
  });

  it("默认 seed 不含固定值（两次调用拿到的键不同）", () => {
    const a = nextOperationKey("", "p", "fp", null);
    const b = nextOperationKey("", "p", "fp", null);
    expect(a.key).not.toBe(b.key);
  });
});
