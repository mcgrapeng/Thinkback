# 归档

这里的文档是**已完成或已废弃**的历史记录，保留只为解释「当时为什么这么决定」，
不作为当前口径，也不进智能体的常规上下文。

## 什么进这里

| 类别 | 判据 |
| --- | --- |
| `plans/` | 实施计划：任务清单已执行完，勾选框是历史记录。7 份，170 KB。 |
| `specs/` | 自标「历史文档 / 已废弃」的设计稿，或已被现行文档取代的早期稿。2 份，28 KB。 |

## 什么不进这里

**仍被按编号引用的决策表不进归档。**
`docs/specs/2026-10-26-thinkback-memory-plugin-design.md` 里的 D1–D16 是活编号 ——
`.env.example`、`CONTEXT.md`、`docs/API.md`、`docs/GRPC.md`、`docs/MCP.md`、
`k8s/networkpolicy.yaml`、`src/thinkback/api/*.py`、`src/thinkback/infra/config.py`、
`src/thinkback/mcp/*.py`、`tests/unit/test_admin_api.py` 共 20 余处按 `D1` / `D10`
这样的编号引用它们。归档那份等于把编号的定义删掉、引用留着，读者（和智能体）
只拿到一个没有出处的编号。

判断依据不是「文档旧不旧」，是**有没有人还在引用它**：
`tests/unit/test_doc_drift_contract.py` 的死链守卫会抓 Markdown 链接，
但源码 docstring 里的编号引用要靠这条说明守住。

## 归档不等于免责

归档文档里的相对链接仍然要能解析（死链守卫覆盖全仓库被跟踪的 `.md`），
文档里声称的 `make` 目标仍然必须存在（`test_command_docs_only_reference_
existing_make_targets` 覆盖操作手册）。归档改的是「读者范围」，不是「可以腐烂」。
