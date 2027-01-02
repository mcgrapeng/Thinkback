# Thinkback

Python 3.12 记忆服务（FastAPI + gRPC + SQLAlchemy）与 React 管理台。

工程命令统一走 `Makefile`；完成定义是 `make check` 全绿。

## 本机沙箱内跑 Python 命令

**只在 macOS 沙箱环境（agent 的 bash 沙箱）下适用**，CI 与普通开发机的
`uv run` 正常，照常走 `Makefile` 即可。

沙箱里 `uv run` 会 panic：`system-configuration` crate 读 macOS 动态存储
拿到 NULL 对象，进程在解析阶段就死掉（退出码 101），**不是**项目代码的问题。
后果是 `make check` 挂在第一步（`format-check`），且任何内部调用 `uv run` 的
子步骤（如 `tests/eval/check_pytest_baseline.py` 的用例收集）会静默失败。

**绕过方式：直接调 `.venv` 里的可执行文件**，不经过 `uv run`：

```bash
.venv/bin/ruff format --check .    # 等价于 make format-check
.venv/bin/ruff check .              # 等价于 make lint
.venv/bin/mypy src                  # 等价于 make typecheck
.venv/bin/pytest                    # 等价于 make test
```

`Makefile` 里 `uv run --group dev X` 的语义就是「用 `.venv` 里的 X」，
所以直调等价。只有需要 `uv` 额外拉依赖的目标（如 `proto-gen` 的
`grpcio-tools`）没有现成入口。

**要跑 `make check` 本身**时，用 shim 把 `uv run` 映射到 venv：
在 `/tmp` 下放一个可执行的 `uv`，把 `uv run --group dev X` 转成
`.venv/bin/python3 -m X`，然后 `PATH` 指过去再跑 `make check`。
shim 必须同时映射 `python` 与 `mutmut`（mutation-audit 用），否则变异审计
会退化成「跑了个普通 python」。`/tmp` 会被清理，shim 丢了要重建。
