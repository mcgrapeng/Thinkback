# 常用工程命令入口；生产部署以 Kubernetes 为准，Compose 只用于本地调试。
# IMAGE：本地或生产镜像仓库名称，发布时可覆盖为完整 registry/repository。
IMAGE ?= thinkback
# VERSION：镜像标签，生产建议覆盖为 git SHA、语义版本或不可变构建号。
VERSION ?= 0.1.0
# K8S_DIR：Kustomize 部署目录，环境 overlay 可覆盖为其他目录。
K8S_DIR ?= k8s
.PHONY: fmt format-check lint typecheck test test-fast test-baseline coverage check test-ui test-behaviour test-visual mutation-audit-ui test-e2e test-fuzz eval readiness audit load-smoke mutation-audit gate-real gate-contract k8s-validate hooks-install hooks-run dev dev-up dev-down image-build k8s-render k8s-apply k8s-delete proto-gen migration-up migration-downgrade-1 migration-status migration-history migration-revision

proto-gen:
	# 固定生成器版本：不固定时 grpcio-tools 升级会产出大量无关 diff。
	# 生成后跑 ruff format —— 仓库里的生成代码是格式化过的。
	uv run --with "grpcio-tools==1.69.0" python -m grpc_tools.protoc \
		-I proto \
		--python_out=src/thinkback/rpc \
		--grpc_python_out=src/thinkback/rpc \
		--pyi_out=src/thinkback/rpc \
		proto/memory.proto
	sed -i '' 's/^import memory_pb2 as memory__pb2$$/from thinkback.rpc import memory_pb2 as memory__pb2/' \
		src/thinkback/rpc/memory_pb2_grpc.py
	uv run --group dev ruff format src/thinkback/rpc/

fmt:
	uv run --group dev ruff format .

format-check:
	uv run --group dev ruff format --check .

lint:
	uv run --group dev ruff check .

typecheck:
	uv run --group dev mypy src

test:
	uv run --group dev pytest -v --junitxml=junit.xml

# 用例防回血基线：删掉一条用例必须是个显式动作（连带更新基线文件）。
# 变异基线盯的是「变异体有没有被杀掉」，看不见用例本身被删。
# 复用 test 那次跑的 junit 报告：门禁校验的是**同一场**跑的用例。再跑一遍
# 等于拿另一场的结果对基线 —— flaky 会被放大成两次不同的结论。
test-baseline: test
	uv run --group dev python tests/eval/check_pytest_baseline.py --junit junit.xml

# 本地快环：testmon 只跑受本次改动影响的用例（提交前仍以 make check 为准）
test-fast:
	uv run --group dev pytest --testmon -q

# 顺序依赖检查：把整份单测按随机顺序再跑一遍。
#
# 「单独跑绿、跟别人一起跑红」的用例是变异审计的隐形杀手：mutmut 按覆盖图
# 跑用例（按名字排序），顺序跟文件里的定义顺序不一样。第十轮实测：一条
# gRPC 用例在乱序下挑到了被下架的记忆 → UpdateMemory 报 not found → 那一批
# 变异体全被判成「被杀」，结论是假的
# （docs/report/2026-11-01-thinkback-round10-testing-sweep.md §2.4）。
#
# 打乱由 pytest-random-order 在**同一个 pytest 进程内**完成。
#
# 为什么不再用「收集 id → 打乱 → xargs 逐条跑」：GNU xargs 的默认命令行上限
# 是 128 KiB，整份单测的 id 列表远超这个量，于是每条用例被拆成**多次 pytest
# 调用**（CI nightly 实测：seed 20261101 拆 3 次、20261102 拆 4 次）。后果：
#   1) 跨块边界的相邻关系根本没被测到 —— 顺序依赖恰恰出现在「谁紧挨着谁」；
#   2) 每次调用都是独立进程，模块级/全局状态的污染在块边界被重置；
#   3) addopts 的 -q 叠加命令行的 -q 变成 -qq，pytest 的汇总行被吞掉，
#      日志里看不到「跑了多少条、过了多少条」。
# 单进程随机顺序把这三条一起解决，且不再依赖 xargs 行为。
ORDER_SEEDS ?= 20261101 20261102

test-order:
	@for seed in $(ORDER_SEEDS); do \
		echo "== 顺序依赖检查 seed=$$seed"; \
		uv run --group dev pytest -o addopts= --random-order-bucket=global \
			--random-order-seed=$$seed tests/unit || exit 1; \
	done

# 覆盖率硬门禁（行覆盖率）。它曾在 2026-10-19 被降级为「观测水位」—— 理由是
# 行覆盖率衡量「这行被执行过」，不衡量「结果对不对」（_verify_secret 恒真函数
# 在 95.9% 覆盖率下活着）。但水位写了就得对得上：大块代码悄悄没人跑时，
# 其它门禁看不出来（变异审计只变异被覆盖到的代码，没覆盖的它根本看不见）。
# 因此恢复为硬门禁：低于 COVERAGE_FLOOR 即非零退出；进 nightly（不进 make check，
# 免得 PR 门禁再多跑一遍整套单测）。
# 覆盖率地板的唯一真相在 pyproject.toml 的 [tool.coverage.report] fail_under。
# 这里从那里读，不再单独写一个数字 —— 两处各写一份必然漂移，而漂移的方向
# 通常是「pyproject 那份更严、Makefile 那份更松」，于是门禁比看起来松。
# 想改地板：改 pyproject.toml 一处即可。
COVERAGE_FLOOR = $(shell uv run --group dev python -c "import tomllib;print(tomllib.load(open('pyproject.toml','rb'))['tool']['coverage']['report']['fail_under'])" 2>/dev/null || echo 92)

coverage:
	uv run --group dev pytest --cov=thinkback --cov-report=term-missing --cov-report=xml -v
	@uv run --group dev python -c "import sys, xml.etree.ElementTree as ET; f=float('$(COVERAGE_FLOOR)'); r=float(ET.parse('coverage.xml').getroot().get('line-rate',0))*100; print(f'行覆盖率 {r:.1f}%，地板 {f:.0f}%'); sys.exit(0 if r >= f else 1)"

# 完成定义：格式 / lint / 类型 / 单元测试 / 顺序依赖 / 变异审计 / 评测 / 就绪评测 全绿。
# 单元测试进 check：否则单测红着 check 照样绿 —— 门禁漏门。
# test-order 进 check：顺序依赖的用例「单独跑绿、一起跑红」，不换顺序
# 发现不了；而它们会让变异审计的整批判定变假（见 test-order 的注释）。
# 全程离线确定：不触真实 PG / Milvus / LLM，不需要任何凭证。
check: format-check lint typecheck test test-baseline test-order mutation-audit eval readiness gate-contract

# 前端组件测试（vitest，确定性无网络）
test-ui:
	cd web && npm run test-ui

# 管理台渲染层回归（Playwright + VITE_USE_MOCK，自动起 vite dev）。
#
# 为什么单独一层：vitest 那层几乎全是 `expect(SOURCE).toMatch(...)` ——
# 断言**源码文本**里有没有某个字符串，而不是断言**渲染后的行为**。
# 这类测试会把 bug 固化（touch-targets.test.ts 曾要求源码里必须出现 `-m-4`，
# 而那正是热区侵占邻居的根因）。这一层用真实浏览器验证交互。
#
# 浏览器缺失时跳过而不是失败：CI 镜像不一定装了 Playwright 浏览器，
# 让「没装浏览器」变成「门禁红」会让人绕过整个门禁。
test-behaviour:
	@if [ -d "$$HOME/Library/Caches/ms-playwright" ] || [ -d "$$HOME/.cache/ms-playwright" ]; then \
		cd web && npm run test-behaviour; \
	else \
		echo "跳过：未安装 Playwright 浏览器（npx playwright install chromium）"; \
	fi

# 管理台端到端冒烟（Playwright + VITE_USE_MOCK，自动起 vite dev）
test-e2e:
	uv run --group dev pytest tests/e2e -v

# 管理台视觉回归（Playwright 截图基线）。
#
# 补的是这一层的空白：vitest 断言源码文本、test-behaviour 断言交互，
# 两者都看不出「样式悄悄跑偏」（间距 3px→4px、某个间距类被删掉、
# 暗色主题下某个硬编码浅色把对比度拉垮）。
#
# 基线是像素，而像素取决于字体栅格化（macOS CoreText ≠ Linux FreeType）。
# 2026-12-30 起这件事已解掉，两处同时改：
#   1. 中文字体自托管（@fontsource/noto-sans-sc 简体中文子集，OFL-1.1）——
#      不再走系统字体，两端用同一份 woff2 里的同一套字形。
#   2. playwright.config.ts 加了确定性渲染的 Chromium 旗标（--disable-lcd-text
#      等）—— Linux 默认的 LCD 子像素渲染（中文带红蓝彩边）被关掉，两端的
#      抗锯齿路径拉到同一条。
# 实测 mac vs GitHub ubuntu-latest：1.94%（系统字体）→ **0.04%**（自托管+旗标），
# 远低于 maxDiffPixelRatio=0.02。所以基线不再绑定平台，mac 上生成即可：
#   scripts/gen-visual-baselines.sh
# 需要复现「CI runner 上生成的像素」时才用 scripts/check-visual-baselines.sh。
#
# 浏览器缺失时跳过而不是失败：理由同 test-behaviour。
test-visual:
	@if [ -d "$$HOME/Library/Caches/ms-playwright" ] || [ -d "$$HOME/.cache/ms-playwright" ]; then \
		cd web && npm run test-behaviour:visual; \
	else \
		echo "跳过：未安装 Playwright 浏览器（npx playwright install chromium）"; \
	fi

# 管理台视觉回归的**确定性**门禁（同一份代码两次渲染必须逐字节相同）。
#
# 与 test-visual 互补，两个问题：
#   - test-visual：「渲染结果符合预期吗」（当前 vs 静态基线）
#   - test-determinism：「渲染结果稳定吗」（这次 vs 上次）
#
# 为什么必须有后者：基线比对有一个 maxDiffPixelRatio 阈值，**抖动在阈值
# 内是绿的**。实测（2026-12-31）总览页两次独立运行相差 108,601 px
# （2.92%），阈值 2% —— 已经在边缘；不开 reduce 时更糟。
#
# 抖动的两个来源（都实测定位过）：
#   1. 时间在走 —— 倒计时（RefreshCountdown）与「上次同步」（StaleIndicator）
#      每秒变一次，截图的像素跟着变。
#   2. CSS 入场级联带 animation-delay —— fill-mode: both ⇒ 延迟期间元素
#      套 0% 关键帧（opacity: 0），截图落在延迟前还是延迟后是两幅画。
#
# 治法都在 spec 里：装钟并**在导航前**暂停（pauseAt 不能回拨）+ 注入
# FREEZE_CSS（必须同时压 animation-delay）。
#
# 浏览器缺失时跳过而不是失败：理由同 test-behaviour。
test-determinism:
	@if [ -d "$$HOME/Library/Caches/ms-playwright" ] || [ -d "$$HOME/.cache/ms-playwright" ]; then \
		cd web && npm run test-behaviour:determinism; \
	else \
		echo "跳过：未安装 Playwright 浏览器（npx playwright install chromium）"; \
	fi

# 管理台可访问性审计（渲染后的对比度 + 焦点指示器可见性）。
#
# 补的是哪块空白：仓库已有的对比度断言（web/src/typography-contrast.test.ts、
# data-viz-contrast.test.ts）全是**token 对 token** —— 它们算「设计令牌之间」
# 的对比度，看不见**渲染后的实际对比度**。
#
# 文字压在渐变/极光/阴影上时，实际对比度与令牌对比度无关。真实案例
# （2026-12-30）：总览页 hero 右舱 12–14px 的 --foreground-muted 灰字压在
# 极光 MeshGradient 最亮的一段上 —— 令牌层面 muted 对 background 远超
# 4.5:1，渲染出来只有 **2.66–3.94:1**，不满足 AA。token 级断言对此
# 完全无感，而这个缺陷**已经真实发生过一次**。
#
# 这一层做的是像素级实测：两帧差分定位字形笔画 → 逐笔画像素取真实背景
# → 算对比度。焦点指示器同理：聚焦前后两帧做差，看画面是否真的变了。
#
# 为什么不接 make check：它要起浏览器、跑 14×2 个页面，比其他门禁慢一个量级；
# 且和 test-behaviour 一样，浏览器缺失时应当跳过而不是失败。
#
# 浏览器缺失时跳过而不是失败：理由同 test-behaviour。
test-a11y:
	@if [ -d "$$HOME/Library/Caches/ms-playwright" ] || [ -d "$$HOME/.cache/ms-playwright" ]; then \
		cd web && npm run test-behaviour:a11y; \
	else \
		echo "跳过：未安装 Playwright 浏览器（npx playwright install chromium）"; \
	fi

# 前端变异审计（Stryker，仅 src/lib/ 下的纯逻辑模块）。
#
# 口径和 Python 侧一致（纯函数 + 有判定分支）。vitest 的断言大多是
# `expect(SOURCE).toMatch(...)` —— 把 `if (x === 0)` 改成 `if (x === 1)`
# 源码断言照样绿，这类测试把 bug 固化。
#
# 一轮约 5 分钟（489 个变异体），所以不进 make check —— 它进 nightly。
#
# 光跑 Stryker 不构成门禁：stryker.config.js 的 thresholds.break 是 null，
# 意味着**分数掉到 0% 也照样退出 0**。所以第二步拿存活基线比对：
# 出现基线之外的新增未杀死变异体就失败（新增盲区）。
mutation-audit-ui:
	cd web && npx stryker run
	node scripts/check-mutation-survivors.mjs

# 自包含质量评测（确定性 fakes）+ 基线门禁；真实链路评测见 tests/script/
eval:
	uv run --group dev python tests/script/run_self_contained_evaluation.py
	uv run --group dev python tests/script/eval/check_baseline.py
	uv run --group dev python tests/script/eval/run_semiconductor_evaluation.py
	uv run --group dev python tests/script/eval/check_baseline.py \
		--report-dir docs/memory/report/semiconductor \
		--baseline tests/eval/baseline_semiconductor.json
	# 确定性抽取回归集的地板（B5 第 2 步）：秒级、确定性，失败即红。
	# 与上面几项的区别：那些测「评测结果」，这项测「Thinkback 自己的抽取链路」。
	uv run --group dev python tests/script/eval/check_extraction_floor.py

# 治理评测的**外部可复核性**：跑一遍，与入库的参考产物逐字比对。
# 与 eval 的区别：eval 看的是「通过率有没有跌」，这条看的是「结果与参考
# 是否逐字一致」—— 前者抓退化，后者抓漂移。ADR-0035。
#
# 用 uv run（项目虚拟环境）：评测 import 仓库的核心模块，那些模块的急切
# 导入链把纯 Python 依赖带进来了（schemas→pydantic、service→loguru、
# backends/__init__→httpx、repositories/__init__→sqlalchemy/asyncpg）。
# 裸 python3 跑必然 ModuleNotFoundError。
#
# 承诺收窄为「第三方不需要起任何服务（数据库 / Milvus / mem0 / LLM）」，
# 不是「不需要装任何包」—— 详见 ADR-0035 §关键发现三。
governance-repro:
	uv run python tests/script/run_self_contained_evaluation.py \
		--output-dir docs/memory/report \
		--compare-canonical tests/eval/reference_self_contained_canonical.json

# 生产就绪评测（PRD harness，确定性 fakes、秒级）。用例必须 100% 通过。
# 条数不写在这里：会漂，写进注释就得再写一条测试去盯它。实际条数看脚本注册表。
#
# 为什么进 check：它此前不在任何门禁里 —— 两条用例断言着已被 ADR-0008 放宽
# 的旧契约（「恰好 user→assistant 两条消息」），通过率一直停在 93.9% 没人知道。
# 「有断言、但没人跑」的脚本是门禁最容易烂掉的地方。
readiness:
	uv run --group dev python tests/script/run_production_readiness_evaluation.py

# 真实栈门禁：需要真实 Milvus + 可达的 LLM/embedding endpoint + 可写的 PG。
# 不进 PR 门禁（要真凭据与真实栈），但进 nightly 与手动触发的 real-stack
# job；门禁的检查契约由 gate-contract 守卫（静态分析，不需要真实栈）。
gate-real:
	uv run --group dev python tests/script/gate_real.py

# 真实栈门禁的检查契约守卫：门禁的检查项与地板必须与入库契约一致。
#
# 为什么要它：门禁少一项检查、地板被调低，**都不会让门禁变红** —— 它照样
# 全绿，只是守护的东西变少了。而真实栈门禁平时只在 nightly / 手动触发时
# 跑，所以「它一直绿」几乎不能说明「它还在检查该检查的东西」。
#
# 这道检查走静态分析（AST 读 gate_real.py 里的 record() 调用），不需要
# 真实栈、不需要凭据，因此能进 make check 与每个 PR 的阻断路径。
gate-contract:
	uv run --group dev python tests/eval/check_gate_contract.py

# API 契约模糊测试（schemathesis，审计层：不进 check，分钟级）
test-fuzz:
	uv run --group dev pytest tests/fuzz -q

# 供应链 CVE 扫描（需网络查漏洞库；进 CI 门禁，check 层保持离线）
audit:
	uv run --group dev pip-audit --skip-editable

# k6 冒烟压测：需真实后端（BASE_URL 指向被测服务）。
# 被测服务的单 IP 限流要调高：压测测的是服务容量，不是限流器
# （MEMORY_RATE_LIMIT_PER_MINUTE=600000 MEMORY_RATE_LIMIT_BURST=10000）。
load-smoke:
	k6 run tests/load/smoke.k6.js

# 变异测试审计：范围见 pyproject [tool.mutmut]。
# mutmut 3.8 即使有存活变异体也退出 0 —— 光跑 mutmut 不算门禁。
# 末步拿 tests/eval/mutation_survivors.json（已验收存活 + 理由）比对，
# 出现**新增**存活 / 无测试变异体即失败。
# 第一步先自愈：mutmut 的「函数↔测试」映射缓存不含测试文件内容，改了测试
# 映射还是旧的，会把有覆盖的变异体误判成「无测试」。
#
# **必须在自己的副本里跑**：mutmut 的状态与变异体都记在 mutants/ 树里，
# 两个 mutmut 实例共用同一棵树会互相写坏（实测：另一个 agent 的审计进程
# 在跑，本进程就静默卡在 5117/5126 不动，所有 worker 停在 0.3% CPU，
# 没有任何报错）。MUTATION_AUDIT_DIR 指向一个隔离副本即可；不设时用
# 仓库内的树（单机单 agent 时没问题）。
#
# **同一台机器上只跑一个审计**：两个审计同时跑（哪怕在不同副本里）会把机器
# 的内存吃干 —— 实测两轮各 8 个 worker 时 swap 用掉 20 GB / 21.5 GB，
# 物理内存只剩 38 MB，审计进程被 OOM 杀掉且**没有任何报错**（进度条停在
# 3802/5083，进程直接消失）。机器内存不够时把 --max-children 调小
# （本轮用 4），或者等另一个审计跑完再跑。
#
# 审计期间**不要改 tests/ 下的任何 .py**：改了会让已算出的变异体结论失效。
# 改**被选中的**测试 ⇒ 只重审它覆盖的那些变异体（增量，分钟级）；改辅助层
# （conftest / 被选中测试 import 的本地 helper）⇒ 影响面无法静态判定，整棵
# 重审（25 分钟级）。判据见 tests/eval/mutation_incremental.py。
MUTATION_AUDIT_DIR ?= .

mutation-audit:
	cd $(MUTATION_AUDIT_DIR) && \
	  uv run --group dev python tests/eval/refresh_mutation_stats.py && \
	  uv run --group dev mutmut run --max-children 8 && \
	  uv run --group dev mutmut results && \
	  uv run --group dev python tests/eval/check_mutation_survivors.py

# 本地开发：后端 7002 / 前端 7001 起步，占用自动顺延（scripts/dev.py）
dev:
	uv run python scripts/dev.py

hooks-install:
	uv run --group dev pre-commit install

hooks-run:
	uv run --group dev pre-commit run --all-files

dev-up:
	docker compose up

dev-down:
	docker compose down

image-build:
	docker build -t $(IMAGE):$(VERSION) .

k8s-render:
	# 只渲染不应用：发布前先确认清单能过 kustomize 构建。
	kubectl kustomize $(K8S_DIR)

k8s-validate:
	# 渲染 + schema 校验 + 环境变量名比对。渲染能过不代表清单合法。
	uv run --group dev python tests/script/validate_k8s_manifests.py

k8s-apply:
	kubectl apply -k $(K8S_DIR)

k8s-delete:
	kubectl delete -k $(K8S_DIR)

# 应用最新迁移（与启动时 lifespan 内自动迁移等价，便于手动/部署前使用）
migration-up:
	PYTHONPATH=src uv run alembic upgrade head

# 回退一个版本（默认回退 1 个 revision）
migration-downgrade-1:
	PYTHONPATH=src uv run alembic downgrade -1

# 查看当前 head 与 applied revision
migration-status:
	PYTHONPATH=src uv run alembic current

# 查看迁移历史
migration-history:
	PYTHONPATH=src uv run alembic history --verbose

# 生成新迁移：make migration-revision m="add xxx"
migration-revision:
	PYTHONPATH=src uv run alembic revision -m "$(m)"
