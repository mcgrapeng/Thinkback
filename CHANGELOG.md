# Changelog

All notable changes to Thinkback will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.6] - 2026-12-15

### Added

- **擦除四档对外落地**（ADR-0020）：删除响应新增 `erase_tier`，声明擦除到了哪一档
  （`unreachable` / `logical` / `physical` / `backup_expiry`），并列出**已知仍可能留有
  原文的位置**（`residual_locations`）。此前实现只有 `purge_state` 三值
  （`unsupported` / `complete` / `partial`），ADR-0001 承诺的四档从未兑现，审计字段
  还写死 mem0 措辞（`mem0_history_purged`）。现在档位由服务层判定而非引擎自报，
  审计字段改为 `erase_tier` / `residual_locations` / `engine_rows_deleted`。
- **定位重塑为「记忆的可证明契约层」**（ADR-0020）：基于对 mem0 / memU / Hindsight /
  OpenViking / claude-mem 的一手源码审计（`docs/research/`，十份文档）—— Thinkback 的
  能力清单 90% 与市面产品重叠，独有的全是治理，而治理不可见、说不清、不会主动被买。
  定位从「治理控制平面」改为「让『记忆被正确管理』可被第三方验证」：治理能力从内部
  机制变成对外可见的产物（擦除回执带档位、记忆带可查谱系、合规导出）。
- 引擎能力声明落地（ADR-0016 第 2 步）：`EngineCapabilities` 显式列出
  RETAIN / RECALL / SCOPED_ERASE 等能力，替代原先 `getattr(backend, "get", None)`
  式的隐式探测；启动期强制校验能力集，缺能力直接阻断启动而不是运行期静默降级。
- 多语言三轴与向量库可插拔（ADR-0018 / ADR-0019）：语言按「输出语言 / 输入语言 /
  存储语言」三轴独立声明；向量库访问收敛到端口层，运行时不再直接依赖具体实现。

### Changed

- Hindsight 部署契约的防线加固：`tests/unit/test_hindsight_deployment_contract.py`
  固化上游变量名清单（`docs/research/upstream/hindsight-v1.3.2-env-vars.txt`，616 个变量），
  不再依赖开发机上的临时目录 —— 那个目录被系统清理后，整条「配置名写错但静默失效」
  的核对会静默 skip，防线形同虚设。上游源码在场时仍会再核对一次。

### Fixed

- **就绪探针读环境代理导致 readiness 503**：`check_mem0_library` 用裸 `OpenAI()`
  构造客户端，httpx 会去读机器上的 `http_proxy` / `all_proxy`。机器配了 SOCKS 代理
  又没装 socksio 时，客户端在**构造阶段**就抛 ImportError。症状最误导人的地方：mem0
  后端本身能正常读写（它走 `trust_env=False`），就绪探针却报 503，两边对不上，排查
  方向被带偏到「服务坏了」。现在显式传 `http_client=httpx.Client(trust_env=False)`。
- 代理隔离的防线从「逐处修」改成「契约拦住」：新增扫描全部服务源码的契约测试，
  任何 `httpx.Client(` / `OpenAI(` 缺 `trust_env=False` 直接失败。这个坑已修过四轮
  （mem0 库 / embedder / 应用层 LLM 客户端 / 就绪探针），每一轮都是漏一处修一处。
- 依赖容器的重启策略：postgres 与 milvus 的 restart policy 从默认的 `no` 改为
  `unless-stopped` —— 机器重启后容器原先会停在「存在但已退出」的状态，需手动
  `docker compose up -d` 才能恢复。

## [0.1.5] - 2026-12-15

### Added

- 引擎可插拔的调研与部署基线（ADR-0016 / ADR-0017）：调研 Hindsight、MemOS 与
  mem0 三个引擎，产出引擎中立端口的设计与 Hindsight 的接入准入条件。ADR-0017 把
  「原文不留引擎侧、删除可复核、抽取失败显性、必须鉴权」四条写成**可执行契约**
  （`tests/unit/test_hindsight_deployment_contract.py`，14 例），而不是文档约定——
  Hindsight 的配置项全用 `os.getenv` 读，变量名写错不报错，只是不生效。
- `domain/engine.py`：引擎中立端口与能力声明。`EngineCapabilities` 显式列出
  RETAIN / RECALL / SCOPED_ERASE 等能力，替代原先 `getattr(backend, "get", None)`
  式的隐式探测；`mem0_adapter.py` 把 mem0 适配到该端口，内部逻辑不动。
- Hindsight 的 k8s 部署物：ConfigMap 段（含监听地址收窄、trace/audit 上界、鉴权
  扩展）、Secret 模板条目、以及只放行 Thinkback namespace 的 NetworkPolicy。
  上游默认监听 `0.0.0.0` 且无鉴权，缺这两样则集群内任何 Pod 都能读写它的
  任何 bank。

### Changed

- 引擎对比评测脚本（`tests/script/eval_engine_comparison.py`）的判定口径：失败
  case 计入分母（原先被静默排除，引擎越不稳剩下的越漂亮）；整条命中率参与
  「不劣于 mem0」的判定（原先只算不判）；新增失败率上限与相对基线的允许差距。
  异常信息在写入报告前脱敏——报告是入库文件，异常消息常带连接串密码。
- Hindsight 的 trace 排除 scope 清单补全：`decision_recall_rerank` /
  `decision_recall_dedup` / `decision_consolidation_triage` 等会把候选记忆原文
  塞进 LLM 请求的 scope 逐个列出。这三个名字没有公共前缀，写 `decision*` 一个
  都匹配不到（上游只支持前缀通配）。

### Fixed

- 仓库内文档残留真实 API key 与内网地址：操作记录里的明文 key 换占位符，
  事故记录里的保留截断形式以便审计；`.env` 与本地凭据文件权限收紧到 `600`。
  密钥未轮换——需在 LLM 服务端操作。

## [0.1.4] - 2026-12-14

### Changed

- Make the sidebar collapsible, defaulting to a 64px icon rail (208px when expanded),
  with the choice persisted in `localStorage`. A fixed 256px sidebar left the seven
  navigation items ending at y=530 with the rest of the column dead space; collapsing
  returns 168px to the main area (its left edge moves from 256px to 88px). Collapsed:
  icons only, with `aria-label` plus a hover tooltip, brand name and group headings
  hidden, links still 47×44px so the 44px touch target holds.
- Drop the active item's background fill. It used `bg-background-muted`, which is the
  hover fill, so "current page" and "pointer hover" looked identical. The active state
  is now only the 3px left indicator plus weight/foreground colour.
- Stop the active item shifting its label by 4px. It switched `pl-4` to `pl-3`; padding
  is now uniform.

### Fixed

- Keep the brand name on one line when the sidebar is expanded. At 208px
  "Thinkback · 治理台" wrapped into "Thinkback · 治理" plus a stray "台".

## [0.1.3] - 2026-12-11

### Fixed

- Fix the "confirm user ID" field on the irreversible user-wide delete silently refusing
  input. Typing a non-matching confirmation only disabled the submit button with no
  `aria-invalid`, no error text and no `title` on the button — measured all three
  absent while the user had no way to learn why the button was dead. `FormField` now
  has an `error` slot that renders a `role="alert"` message under the control and wires
  `aria-invalid` / `aria-describedby` to it.
- Add `aria-modal="true"` to the Radix modal surfaces (`dialog`, `alert-dialog`,
  `sheet`). Radix 1.1.23's Content only sets `role="dialog"` / `aria-labelledby` /
  `data-state` — measured `aria-modal` as null on all three — and the background
  `#root` is not `aria-hidden` while a modal is open (measured `rootAriaHidden: null`),
  so screen readers could read through to the content behind. The hand-rolled onboarding
  dialog already had it; the three Radix wrappers now match.
- Align the govern page's `document.title` with its H1 and sidebar label. Renaming the
  H1 to「治理操作」left `useDocumentTitle("治理操作台")` behind, so the browser tab and
  the in-page heading named the same page two different things.

- Fix the overview distribution grid's `col-span` never applying. `sm:col-span-2
  xl:col-span-3` was passed to `DistributionBars`, which put it on the inner `<Card>`,
  but the grid item was an unclassed wrapper `<div>` — measured `card.gridColumn="span
  3"` against `parentDiv.gridColumn="auto"`. The "记忆状态" card rendered 357px instead
  of 1120px, leaving 763px (68% of the grid) empty. The class now lands on the grid item.
- Fix 24 touch targets below 44px that bypassed `Button`'s `min-h-11`. The audit page's
  copy-target button measured 962×20px (200×20px at 390), the overview governance row
  links 940.8×16px, and "查看全部 →" 60.7×16px. Self-written `<button>` / `<a>` elements
  now declare `min-h-11` themselves; in-sentence links stay exempt per WCAG 2.5.5.
- Fix timeline dots failing WCAG 1.4.11 in light mode. `bg-neutral-strong` (`#98a2b3`)
  measured 2.51–2.58:1 against the card, below the 3:1 threshold for non-text graphics
  (dark mode measured 7.45–7.74:1). Dots now use `bg-neutral` (10.30:1).
- Fix the config page's first-viewport column imbalance. Groups were sorted by
  `localeCompare`, so a card holding one field ("日志") stretched to 2037px with 1863px
  (91%) empty while its neighbour was 224px. Groups now sort by field count descending.
- Fix sidebar navigation triggering a 420ms whole-page View Transition. Sidebar links
  use `AppLink`, so every click ran `startViewTransition` over the `root` snapshot —
  the sidebar itself faded out and back in, with a `translateY(-4px)` shift. Sidebar
  navigation is the console's highest-frequency action and now opts out via
  `transition={false}`.
- Fix distribution bars rendering under 4px for small non-zero values. Measured 9 of 18
  bars below 4px (0.4px at the extreme) in real data, so the bar carried no information
  and the right-aligned number did all the work. Non-zero bars now have a 4px minimum;
  zero stays unrendered so the ratio is never misrepresented.
- Fix key/value rows where the key was smaller than the value: `Row`'s `<dt>` was 12px
  against a 14px `<dd>`, making 25 config labels read like footnotes.
- Fix the 13px `text-[0.8125rem]` value outside the type scale (mobile brand mark), and
  remove the `compact` prop that only existed to apply it.
- Fix `text-body` being silently dropped by `cn()`. It is registered in the twMerge
  `font-size` group alongside the display sizes, so pairing it with a colour class in
  the same `cn()` no longer deletes it.

### Changed

- Make the declared 15px body size real. `body` set `0.9375rem`, but that only applies
  to elements with no font-size class, and Tailwind has no 15px step — measured **zero**
  visible 15px nodes across all seven pages, with 12px at 71–89% of text nodes. A
  `--text-body` token (15px) now backs `text-body`, and 12px is narrowed to genuine
  metadata (timestamps, key caps, badge glyph, table headers, code blocks). Config
  dropped from 84% to 33% 12px and gained 57% at 15px; audit from 89% to 57%.
- Make page H1s pure Chinese and identical to their sidebar labels. Six pages carried a
  Latin uppercase prefix ("MEMORY BROWSER · 记忆浏览器") while the overview did not, and
  the sidebar has no such prefixes — two names for one destination. At 36px the Latin
  glyphs outweigh the Chinese, so the heading read as English shouting over Chinese.
- Sync `DESIGN.md` with the implementation: body type scale, what 12px is reserved for,
  H1 naming, the touch-target exemption for in-sentence links, heat-zone overlap, the
  "`col-span` must land on the grid item" rule, two-column ordering by item count, and
  that `--neutral-strong` is not for dots either.

### Added

- Regression guards for the H1/sidebar naming contract (and the matching
  `document.title` contract), for timeline dots not reverting to `bg-neutral-strong`,
  for `aria-modal` on all three Radix modal wrappers, and for `FormField`'s error slot.
  The existing `bg-neutral-strong` guard asserted the opposite; its premise was
  falsified by the measurement above and it now pins the govern card border instead.

## [0.1.2] - 2026-12-11

### Changed

- Converge the brand mark to a single blue (`#3B6FD4`), replacing the cyan / blue /
  violet palette. The sidebar logo was the only coloured element in an otherwise
  black-and-white interface, and violet already carried the dead-letter status
  meaning. Sidebar logo, favicon, apple-touch-icon, the four `assets/*.svg` and the
  README badges are now in sync.
- Lower the violet status colour's saturation (100% to 34-43%) while keeping the hue,
  so dead-letter stays distinct from failed.
- Raise the minimum font size to 12px. Metadata labels, key caps and badge glyphs were
  10-11px; `Badge`'s `sm` variant affected all nine status badges.
- Remove `uppercase` / `tracking-wider` from Chinese labels and table headers, which
  spaced the characters apart without upper-casing them.
- Replace circular spinners with skeleton placeholders, and `h-screen` with `100dvh`
  so the sticky sidebar survives iOS Safari's collapsing address bar.
- Add `.text-display-md-grid` for multi-column grids: the old `12vw` value was sized
  for a single column and squeezed neighbouring tiles on narrow viewports.
- Turn the six "write semantics" cards on the integration page into a single-column
  `divide-y` list.
- Refresh the README screenshot tour, and drop `03-tasks-list.png` — no README
  referenced it (the task monitor only shows the expanded state).

### Added

- `DESIGN.md` as the single source of truth for the design system.
- `web/take-readme-screenshots.mjs` to regenerate the README screenshot tour.

## [0.1.1] - 2026-12-11

### Changed

- Refresh the README screenshot tour with current light and dark admin console screens.
- Restructure the English and Chinese READMEs with branded badges, collapsible screenshots, and a FAQ.
- Update the triangular brand mark with a cyan, blue, and violet palette.

## [0.1.0] - 2026-10-08

### Added

**Core memory model**
- Three-layer memory architecture (L1 Round Journal / L2 Session Summary / L3 Long-term Memory)
- Bitemporal validity (`valid_at` / `invalid_at`) for fact supersession
- Business index state machine (`ACTIVE` / `DELETED` / `SUPERSEDED` / `SUPPRESSED`)
- Decay sweeper for long-tail memory suppression (opt-in)

**API surface**
- HTTP + gRPC with shared Pydantic schema (26+ endpoints)
- Idempotent writes via `request_id` / `round_id` fingerprints
- Explicit `degraded=True` signal with `degradation_reasons`
- Scoped deletes (`MEMORY` / `SESSION` / `ALL`) with tombstones

**v1 public integration protocol**
- API key + Scope-based auth (`memory:append` / `memory:recall` / `memory:read` / etc.)
- Token Bucket rate limiting (`X-RateLimit-*` headers, `Retry-After`)
- `Idempotency-Key` header for replay-safe writes
- Standardized error codes (`TB-1001` ~ `TB-2003`)
- Tenant isolation (`X-Tenant-Id`)

**Admin dashboard**
- React 19 + Vite + TanStack Query/Router
- 7 pages: Overview / Memory Browser / Tasks / Govern / Audit / Config / Integration
- Overview: 96px hero KPI + sparkline + 5min throughput heatmap + recent audit timeline
- Memory browser: editorial card list + source back-link + ⌘K command palette + j/k keyboard nav
- Tasks: 4 KPI sparklines + retry count chips + expandable detail rows
- Governance: scoped delete with confirmation + update + rebuild + operation ID idempotency
- Audit: timeline view with color-coded action dots
- Config: grouped config with SECRET badges + search aliases
- Integration: API Key management + mem0 prompt editing + protocol reference

**Operability**
- Kubernetes-native liveness/readiness probes
- Prometheus metrics (request latency, queue depth, task states, L3 worker stats)
- Alembic migrations
- 615+ tests (in-memory + fake Mem0 backends)

**mem0 prompt management**
- Real-time editing of `custom_instructions` / `update_memory_prompt` / `memory_answer_prompt`
- 4-stage pipeline explanation for AI engineers
- Tuning tips + examples per prompt

### Dependencies
- Python 3.12+ / FastAPI / SQLAlchemy 2.0 / Mem0 / Milvus / PostgreSQL
- React 19 / Vite 6 / TanStack Query 5 / TanStack Router / Radix UI / Tailwind CSS 4
- gRPC (proto3) / Pydantic v2 / mypy --strict / ruff

---

## [Unreleased]

### Planned
- Webhook event delivery (`memory.extracted`, `memory.superseded`, `memory.deleted`, `task.completed`)
- Python SDK (`thinkback-py`)
- TypeScript SDK (`@thinkback/sdk`)
- Multi-tenant isolation
- SSO integration for admin dashboard
