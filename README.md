<div align="center">

<img src="assets/hero.svg" alt="Thinkback — self-hosted memory service for AI conversations" width="100%">

<p>
  <a href="#03--quickstart"><img src="https://img.shields.io/badge/Quick_start-0C1222?style=for-the-badge&color=3B6FD4" alt="Quick start"></a>
  <a href="https://github.com/mcgrapeng/thinkback/issues"><img src="https://img.shields.io/badge/Issues-0C1222?style=for-the-badge&color=162032" alt="Issues"></a>
  <a href="README.zh-CN.md"><img src="https://img.shields.io/badge/简体中文-0C1222?style=for-the-badge&color=162032" alt="简体中文"></a>
</p>

<p>
  <img src="https://img.shields.io/badge/license-Apache_2.0-0C1222?style=flat-square&labelColor=0C1222" alt="Apache 2.0">
  <img src="https://img.shields.io/badge/python-3.12%2B-3B6FD4?style=flat-square&logo=python&logoColor=white" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/React-19-3B6FD4?style=flat-square&logo=react&logoColor=white" alt="React 19">
  <img src="https://img.shields.io/badge/types-mypy%20strict-3B6FD4?style=flat-square" alt="mypy strict">
  <a href="https://github.com/mcgrapeng/thinkback/stargazers"><img src="https://img.shields.io/github/stars/mcgrapeng/thinkback?style=social" alt="GitHub stars"></a>
</p>

**English** · [简体中文](README.zh-CN.md)

**Self-hosted memory for AI conversations. Three explicit layers, one idempotent API.**

```bash
git clone https://github.com/mcgrapeng/thinkback.git && cd thinkback && make dev
```

API on `:7002`, admin console on `:7001`. Ports shift automatically when taken.

[Docs](docs/) · [Changelog](CHANGELOG.md) · [Roadmap](docs/ROADMAP.md) · [Report a bug](.github/ISSUE_TEMPLATE/bug_report.md) · [Request a feature](.github/ISSUE_TEMPLATE/feature_request.md)

</div>

## What it looks like

<img src="assets/screenshots/01-overview.png" alt="Thinkback admin console in dark theme, showing active memories, 24-hour trends, system pulse and tasks needing attention" width="100%">

<sub>System health, the memory index and failed tasks on one screen. Screenshots use the admin console's built-in demo data.</sub>

**Memory you can trace.** Open a durable fact to see the conversation rounds it came from, with matching text highlighted in the original journal.

<img src="assets/screenshots/02-memories-detail.png" alt="Memory detail drawer showing a durable preference and its source conversation with highlighted text" width="100%">

<details>
<summary>More screens</summary>

**Search and compare memories.** Filter by user, scope and lifecycle state. Select two memories to compare them side by side.

<img src="assets/screenshots/02-memories-list.png" alt="Memory browser with search, lifecycle filters and memory list" width="100%">

**Follow background work.** Expand a failed task for its request ID, scope, retry count, result JSON and error detail.

<img src="assets/screenshots/03-tasks-expanded.png" alt="Task monitor with a failed task expanded to show its details" width="100%">

**Governance with confirmation.** Delete, update and rebuild operations share an audited, idempotent task path.

<img src="assets/screenshots/04-govern-delete.png" alt="Governance console showing the delete memory form" width="100%">

<img src="assets/screenshots/04-govern-update.png" alt="Governance console showing the update memory form" width="100%">

**Audit and configuration.** Review the operation timeline and a read-only configuration view with sensitive values masked.

<img src="assets/screenshots/05-audit.png" alt="Audit timeline showing delete, update and rebuild operations" width="100%">

<img src="assets/screenshots/06-config.png" alt="Read-only system configuration grouped by category with masked values" width="100%">

**Light theme, same interface.** Theme choice persists across visits.

<img src="assets/screenshots/01-overview-light.png" alt="Thinkback overview in light theme" width="100%">

**Mobile**

Navigation collapses into a drawer and lists become cards. Governance is view-only on mobile.

<img src="assets/screenshots/08-mobile.png" alt="Thinkback overview on mobile" width="50%">

</details>

---

## Contents

| | Section | What it covers |
| --- | --- | --- |
| **01** | [Thinkback in 60 seconds](#01--thinkback-in-60-seconds) | What it is, what you get |
| **02** | [How it works](#02--how-it-works) | L1 / L2 / L3, request flow |
| **03** | [Quickstart](#03--quickstart) | Run it, write a round, recall |
| **04** | [Admin console](#04--admin-console) | Seven pages |
| **05** | [Operating it](#05--operating-it) | Performance, config, layout |
| **06** | [License](#06--license) | Apache 2.0, commercial use permitted |
| **07** | [Reference](#07--reference) | API surface, FAQ, doc index |

<img src="assets/rule.svg" alt="" width="100%">

## 01 · Thinkback in 60 seconds

Most AI applications do well in the first conversation and fall apart by the tenth: the assistant forgets a stated preference, forgets yesterday's problem, forgets the tool call you spent three rounds getting right.

Thinkback is the layer that makes an AI application's memory **verifiable**. It keeps three kinds of memory in explicit, independent layers and exposes them over one HTTP / gRPC API. The long-term engine is [Mem0](https://github.com/mem0ai/mem0); storage is PostgreSQL and Milvus.

It is not "another memory store." What it adds is the part memory systems usually cannot show you: **where a fact came from, which version of your policy produced it, whether it is still within its retention window, and whether the text is really gone after an erase.**

<table>
<tr>
<td width="50%" valign="top">

**Three layers that never collide**

Short-term context, the running session summary, and durable facts each belong to one layer. No cross-layer writes, no accidental overwrites.

</td>
<td width="50%" valign="top">

**Idempotent by construction**

`journal_id` and `request_id` fingerprints make every write safe to replay. Send the same round twice, get the same result.

</td>
</tr>
<tr>
<td width="50%" valign="top">

**Honest failure**

When the LLM or the vector store is unavailable, the response carries `degraded=true` and `degradation_reasons`. A partial answer is never dressed up as a complete one.

</td>
<td width="50%" valign="top">

**HTTP and gRPC, one schema**

Pydantic models are the single source of truth. Pick either protocol; `mypy --strict` covers the whole chain.

</td>
</tr>
<tr>
<td width="50%" valign="top">

**An admin console you can use**

React 19 console: inspect every memory, replay every task, revoke or supersede on demand, with a ⌘K command palette and full keyboard navigation.

</td>
<td width="50%" valign="top">

**You stay in control**

Postgres, Milvus and Mem0 are all open source. Kubernetes-native, with liveness and readiness probes plus Prometheus metrics.

</td>
</tr>
</table>

### Also in the box

| Area | What you get |
| --- | --- |
| **Memory model** | Three layers (L1 / L2 / L3) with bi-temporal validity. Superseding a fact keeps its history |
| **Lifecycle** | Index state machine `ACTIVE` / `DELETED` / `SUPERSEDED` / `SUPPRESSED`, decoupled from backend storage state |
| **Reliability** | Task state machine, optimistic locking, retry budget, dead-letter queue, orphan reclamation on cold start |
| **Governance** | Scoped delete (`MEMORY` / `SESSION` / `ALL`) with tombstones, plus full audit trail |
| **Integration** | Internal-network HTTP / gRPC surface: no caller auth on the business plane, per-caller rate limiting, `Idempotency-Key` idempotency |
| **Type profiles** | `profiles/` defines admission, retention and TTL per namespace |
| **Operations** | K8s manifests, Helm chart, Alembic migrations, Prometheus metrics, deterministic test suite |

<img src="assets/rule.svg" alt="" width="100%">

## 02 · How it works

### Three layers, one direction of flow

<table>
<tr>
<td width="33%" valign="top">

**L1 · Short-term context**

Raw conversation rounds (journal). Stored verbatim, addressed by session and round, the provenance anchor for everything above.

</td>
<td width="33%" valign="top">

**L2 · Session summary**

A running condensed summary. Rolls forward as the conversation advances, giving the model fast context.

</td>
<td width="33%" valign="top">

**L3 · Durable facts**

Persistent facts and preferences extracted from conversation. Written to the vector index, recallable across sessions.

</td>
</tr>
</table>

Writes flow downward: L1 lands, then L2 updates, then L3 extraction is queued. Deletes propagate the same way and leave tombstones, so an erased round cannot be rewritten.

<img src="assets/architecture.svg" alt="Thinkback architecture" width="100%">

### Request flow

```
POST /v2/memory/events
  → idempotency check (event_id fingerprint)
  → L1 write to journal
  → L2 update session summary
  → queue L3 extraction task (async)
  → return task_id

POST /v2/memory/recall
  → query L1 / L2 / L3 in parallel
  → merge, rank, deduplicate
  → return memories + degraded status
```

L3 extraction is asynchronous: the write returns `status="accepted"` and you poll `GET /v2/memory/tasks/{task_id}` for the terminal state. Recall is synchronous, with the LLM and the vector store on that path, so its latency is set by your endpoints.

<img src="assets/rule.svg" alt="" width="100%">

## 03 · Quickstart

### Run the service

Requires Python 3.12+, PostgreSQL and Milvus.

```bash
make dev          # API on :7002, console on :7001
```

```bash
curl http://localhost:7002/health/ready
```

### Write a memory round

```bash
curl -X POST http://localhost:7002/v2/memory/events \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: idem_001" \
  -d '{
    "request_id": "req_001",
    "user_id": "u_8421",
    "session_id": "s_001",
    "event": {
      "event_id": "e_001",
      "source": "chat_round",
      "role": "user",
      "payload": "I usually write Python in Neovim.",
      "occurred_at": "2026-10-27T08:00:00Z"
    },
    "namespace": "thinkback"
  }'
```

`event_id` is the idempotency anchor and must be globally unique. In async mode the response is `status="accepted"`; poll the returned `task_id` for the terminal state.

### Recall relevant memory

```bash
curl -X POST http://localhost:7002/v2/memory/recall \
  -H "Content-Type: application/json" \
  -d '{
    "user_id": "u_8421",
    "session_id": "s_001",
    "query": "Which editor does the user prefer?",
    "l3_limit": 5,
    "namespace": "thinkback"
  }'
```

The response carries `degraded` and `degradation_reasons`: when any dependency is down, you learn which layer degraded.

### Integrating a business system

The full contract is in [docs/API.md](docs/API.md). SDK usage in [docs/SDK.md](docs/SDK.md), MCP integration in [docs/MCP.md](docs/MCP.md).

<img src="assets/rule.svg" alt="" width="100%">

## 04 · Admin console

Seven pages covering the full path from system health down to verifying a single memory. The [screenshot tour](#what-it-looks-like) shows the current interface.

<table>
<tr>
<td width="50%" valign="top">

**Overview**

Active memory count, failed tasks and L3 queue depth on one screen. Refreshes every 30 seconds, with a 24-hour trend and a 5-minute throughput heatmap.

</td>
<td width="50%" valign="top">

**Memory browser**

Search by user and status, open any memory for its source back-link: which conversation rounds it was extracted from, highlighted against the original text. Compare two side by side.

</td>
</tr>
<tr>
<td width="50%" valign="top">

**Tasks**

Running, failed and dead-letter in separate tabs. Expand a row for the error detail and result JSON, with retry count and dead-letter threshold visible.

</td>
<td width="50%" valign="top">

**Governance**

Delete, update and rebuild. A global delete requires retyping the `user_id` to confirm, and every operation is audited.

</td>
</tr>
<tr>
<td width="50%" valign="top">

**Audit**

A timeline view, filterable by action, expandable to the detail JSON. Read-only and tamper-evident.

</td>
<td width="50%" valign="top">

**Config**

A read-only view of runtime configuration with sensitive values masked. Searchable in English and Chinese, with aliases.

</td>
</tr>
</table>

The integration page lists the current API contract and error codes as a reference.

<img src="assets/rule.svg" alt="" width="100%">

## 05 · Operating it

### Performance

Real stack, 4 concurrent, k6 load test: 168/168 checks passed, `http_req_failed = 0.00%`.

| Load | p95 | Gate threshold |
| --- | --- | --- |
| `POST /v2/memory/events` | 178 ms | 1000 ms |
| `POST /v2/memory/recall` | 198 ms | 500 ms |

Figures from the [production readiness report](docs/report/2026-10-28-thinkback-production-readiness.md). L3 extraction runs asynchronously, so end-to-end latency is dominated by the LLM and embedding endpoints you configure.

<img src="assets/performance.svg" alt="p95 latency comparison" width="100%">

### Configuration

All runtime configuration comes from environment variables. The complete list is in [`.env.example`](.env.example): copy it to `.env` and fill in the values. How to manage configuration and credentials, and why a misspelled variable name fails silently, is covered in [docs/CONFIGURATION.md](docs/CONFIGURATION.md).

### Project layout

```
src/thinkback/
├── api/           FastAPI routers (business /v2/memory, admin /admin/api)
├── domain/        Entities, enums, memory type registry
├── infra/         Configuration, database, models
├── memory/        MemoryService, repositories, extraction
├── mcp/           MCP server
└── rpc/           Generated gRPC code
web/               React 19 admin console
k8s/               Kustomize manifests
profiles/          Per-namespace memory type profiles
```

### Development

```bash
make test          # deterministic unit/integration suite
make test-ui       # frontend component tests (vitest)
make test-e2e      # Playwright end-to-end smoke (includes axe a11y scan)
make check         # definition of done: format + lint + typecheck + test + mutation + eval
```

Operations in [docs/RUNBOOK.md](docs/RUNBOOK.md), architecture in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

<img src="assets/rule.svg" alt="" width="100%">

## 06 · License

[Apache License 2.0](LICENSE).

Use it, modify it, distribute it, including commercially. The only requirement is that you keep the copyright notice and the disclaimer.

Apache 2.0 also carries an explicit patent grant: contributors license their patents to users of their contributions, and that grant terminates if a user sues the project over patents. That clause protects both adopters and contributors.

<img src="assets/rule.svg" alt="" width="100%">

## 07 · Reference

### API surface

Business plane `/v2/memory/*`, internal network, no caller authentication:

| Method | Path | Description |
| --- | --- | --- |
| POST | `/v2/memory/events` | Write one raw event (`event_id` is the idempotency anchor) |
| POST | `/v2/memory/recall` | Recall L1 / L2 / L3 memory, returning degradation status |
| POST | `/v2/memory/update` | Edit a single ACTIVE long-term memory |
| POST | `/v2/memory/delete` | Delete by single memory / session / whole user |
| POST | `/v2/memory/suppress` | Logical takedown, no longer recallable |
| POST | `/v2/memory/erase` | Physically erase L1 / L2 / L3 and backend vectors |
| GET | `/v2/memory/types` | List registered memory types and their policies |
| GET | `/v2/memory/items` | List long-term memories (`user_id` required) |
| GET | `/v2/memory/items/{memory_id}` | Single long-term memory detail |
| GET | `/v2/memory/tasks/{task_id}` | Query a background task's terminal state |
| GET | `/v2/memory/l3/background-status` | L3 background write queue status |

The admin plane `/admin/api/*` has 12 endpoints, listed in [docs/API.md](docs/API.md).

### FAQ

<details>
<summary><b>Why not just wire up Mem0 directly?</b></summary>

Mem0 is the L3 engine, not a complete service. Thinkback adds the L1 / L2 layers, bi-temporal validity, scoped delete with tombstones, the task state machine, audit trail and the admin console.

</details>

<details>
<summary><b>Why no authentication on an internal deployment?</b></summary>

The trust boundary is the network boundary. The service assumes callers sit on a controlled internal network (Kubernetes NetworkPolicy default-deny, no public exposure). The admin plane can delete every memory of any user, so the network boundary has to hold it.

</details>

<details>
<summary><b>The write returned <code>accepted</code> but the memory is not there yet?</b></summary>

L3 extraction is asynchronous. Poll `GET /v2/memory/tasks/{task_id}` for the terminal state, or set `memory_l3_write_mode` to `sync`.

</details>

<details>
<summary><b>Can I replay a round after erasing it?</b></summary>

No. Once a round is physically erased, replaying the same `round_id` returns 409 (TB-1005). Use a new `round_id`.

</details>

<details>
<summary><b>How does rate limiting work?</b></summary>

The business plane buckets by client IP: 600 requests/minute, burst 50. Over the limit returns 429 (TB-1007) with a `Retry-After` header.

</details>

### Documentation

| Document | Contents |
| --- | --- |
| [docs/API.md](docs/API.md) | API contract, error codes, idempotency semantics |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Three-layer design, state machines, repositories |
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md) | Environment variable list and credential management |
| [docs/SDK.md](docs/SDK.md) | SDK usage |
| [docs/MCP.md](docs/MCP.md) | MCP server integration |
| [docs/RUNBOOK.md](docs/RUNBOOK.md) | Operations manual, real-stack gates |
| [docs/ROADMAP.md](docs/ROADMAP.md) | Roadmap |
| [docs/adr/](docs/adr/) | 26 architecture decision records, each stating the decision, the reason and the cost |

### Community

- [Report a bug](.github/ISSUE_TEMPLATE/bug_report.md)
- [Request a feature](.github/ISSUE_TEMPLATE/feature_request.md)
- [Contributing guide](CONTRIBUTING.md)

### Acknowledgments

The long-term memory engine is based on [Mem0](https://github.com/mem0ai/mem0). Vector storage is based on [Milvus](https://milvus.io).

## Star history

<div align="center">

<a href="https://star-history.com/#mcgrapeng/thinkback&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=mcgrapeng/thinkback&type=Date&theme=dark">
    <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=mcgrapeng/thinkback&type=Date">
    <img alt="Star history for Thinkback" src="https://api.star-history.com/svg?repos=mcgrapeng/thinkback&type=Date" width="100%">
  </picture>
</a>

</div>

---

<div align="center">

[Apache License 2.0](LICENSE) © Thinkback contributors

<br>

[Issues](https://github.com/mcgrapeng/thinkback/issues) · [Releases](https://github.com/mcgrapeng/thinkback/releases) · [简体中文](README.zh-CN.md)

</div>
