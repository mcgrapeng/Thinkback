# Changelog

All notable changes to Thinkback will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
