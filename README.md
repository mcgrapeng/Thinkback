<div align="center">

<img src="assets/hero.svg" alt="Thinkback — a pluggable memory service for enterprise AI assistants" width="100%">

<p>
  <a href="#03--quickstart"><img src="https://img.shields.io/badge/Quick_start-0C1222?style=for-the-badge&color=3B6FD4" alt="Quick start"></a>
  <a href="https://github.com/mcgrapeng/thinkback/issues"><img src="https://img.shields.io/badge/Issues-0C1222?style=for-the-badge&color=162032" alt="Issues"></a>
  <a href="README.zh-CN.md"><img src="https://img.shields.io/badge/Chinese-0C1222?style=for-the-badge&color=162032" alt="Chinese"></a>
</p>

<p>
  <img src="https://img.shields.io/badge/license-Apache_2.0-0C1222?style=flat-square&labelColor=0C1222" alt="Apache 2.0">
  <img src="https://img.shields.io/badge/python-3.12%2B-3B6FD4?style=flat-square&logo=python&logoColor=white" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/React-19-3B6FD4?style=flat-square&logo=react&logoColor=white" alt="React 19">
  <img src="https://img.shields.io/badge/types-mypy%20strict-3B6FD4?style=flat-square" alt="mypy strict">
  <a href="https://github.com/mcgrapeng/thinkback/stargazers"><img src="https://img.shields.io/github/stars/mcgrapeng/thinkback?style=social" alt="GitHub stars"></a>
</p>

**English** · [Chinese](README.zh-CN.md)

**A pluggable memory service for enterprise AI assistants.** Thinkback turns assistant events
into recallable, governable memory across three layers — raw rounds (L1), session context
(L2), durable facts (L3) — exposed over HTTP, gRPC and MCP. The L3 memory engine is pluggable:
a capability-declaring engine port plus an engine registry, selected with `MEMORY_ENGINE`
(default `mem0`, with `hindsight` also shipped). Governance stays in the service layer and does
not move when the engine does: pre-retrieval admission, retention, erase with per-location proof,
an append-only audit trail, and an honest `degraded` flag. Governance *strength* follows the
capabilities the chosen engine actually declares — a capability it cannot back degrades in the
response instead of being silently dropped.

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
| **01** | [What Thinkback actually does](#01--what-thinkback-actually-does) | The governance contract, the engine port behind it, and where it stops |
| **02** | [How it works](#02--how-it-works) | L1 / L2 / L3, request flow, the pluggable engine port and registry |
| **03** | [Quickstart](#03--quickstart) | Run it, write a round, recall, then gate recall by identity |
| **04** | [Admin console](#04--admin-console) | Eight pages |
| **05** | [Operating it](#05--operating-it) | Performance, config, layout |
| **06** | [License](#06--license) | Apache 2.0, commercial use permitted |
| **07** | [Reference](#07--reference) | API surface, FAQ, doc index |

<img src="assets/rule.svg" alt="" width="100%">

## 01 · What Thinkback actually does

Most AI applications do well in the first conversation and fall apart by the tenth: the
assistant forgets a stated preference, forgets yesterday's problem, forgets the tool call
you spent three rounds getting right. Adding a memory store fixes the forgetting — and
introduces a second set of problems: who may see each memory, how long it lives, what
happens when the user asks for it to be gone, and what happens when the engine underneath
changes. Thinkback is a service built for both halves of that job.

<table>
<tr>
<th width="25%" align="left">What you need</th>
<th width="75%" align="left">What Thinkback gives you</th>
</tr>
<tr>
<td><b>Memory that survives the session</b></td>
<td>Three explicit layers — L1 raw conversation rounds, L2 session context view, L3 durable
facts — written in one direction, with provenance back to the original event.</td>
</tr>
<tr>
<td><b>Not locked to one engine</b></td>
<td>L3 sits behind a capability-declaring engine port and an engine registry.
<code>MEMORY_ENGINE</code> selects the adapter (default <code>mem0</code>; the package also
ships a <code>hindsight</code> adapter). Swapping the
engine changes the L3 adapter, not L1/L2 or the governance contract.</td>
</tr>
<tr>
<td><b>Memory you can operate</b></td>
<td>Identity-gated recall that filters before retrieval, scoped delete and erase with
per-location proof, retention, an append-only audit trail, and <code>degraded</code> +
<code>degradation_reasons</code> on every recall.</td>
</tr>
</table>

### Built in, not delegated to the assistant

Traceability is part of the contract: `GET /v2/memory/export` returns what is known per
memory — `policy_version`, `extraction_prompt_version`, `extractor`, `trust_level`,
`suppressed_reason`, `processing_stopped` — and a recall reports `suggested_action` plus
`filtered_out`, a count only and never the blocked content.

| Capability | What it does |
| --- | --- |
| **Identity-gated recall** (ADR-0022) | An access-control layer in the recall path, checked from a `requester` identity and enforced **inside the retrieval query**, not by trimming results afterwards (engines that cannot filter before top-k degrade visibly — see [What governance does, and where it stops](#what-governance-does-and-where-it-stops)). If a deployment turns admission on and a request arrives without an identity, it fails closed — it never silently degrades to "no filtering". **The caller supplies `requester` and `group_ids`; the service does not authenticate them.** Set `TRUSTED_REQUESTER_HEADER` and `TRUSTED_GROUPS_HEADER` to have the authenticating gateway inject both values and make the service reject mismatched claims. The gateway must strip client-supplied copies of these headers. A requester may differ from `user_id` for legitimate proxy access. |
| **Four-state action semantics** (ADR-0023) | Recall returns a suggested action, not just items: `answer`, `answer_redacted` (visible but detail-limited), `refuse` (it exists and you may not see it), `no_memory`. Plus `filtered_out`, a count only — never the blocked content. |
| **Erase proof, signed by the service** (ADR-0020) | Salted SHA-256 digests per storage location, so the digest matches the content at that location. Every scan records one of three verdicts — `not_found`, `found`, `not_scannable`. "Couldn't look" is reported, never folded into "not there". `vector_store`, `engine_history` and `local_index` are really re-queried; `backups` is always reported `not_scannable` because snapshots are out of the service's hands. The proof is still service-attested. **The independent verifier (ADR-0024) now exists**: `thinkback-verify-erase` re-checks a proof against the stores directly — without starting the service and without trusting the service's own scan verdicts — and reports its own conclusion (exit 0 = clean, 1 = residue found, 2 = could not verify). |
| **Five declared erase tiers** (ADR-0001, ADR-0026) | `unreachable` / `logical` / `physical` / `backup_expiry` / `processing_stopped`. `backup_expiry` exists to say "we cleared what we control; snapshots are out of our hands" — it never claims the text is gone. `processing_stopped` is a fifth tier for "keep the bytes, stop touching them" — an active declaration, not an admission of capability. In a real deployment an erase lands on `logical` (a controllable location may still hold text, or the engine cannot purge its history) or on `backup_expiry` / `processing_stopped`, because `backups` is always `not_scannable` and therefore always residual; `physical` is only reachable when a backup scan reports clean, which no scanner does today, and `unreachable` is the ceiling when the engine lacks scope deletion. |
| **A pluggable engine port with declared capabilities** (ADR-0016) | The L3 engine sits behind the `MemoryEngine` port with 13 capability flags (hybrid keyword search, point lookup, history purge, source-ref lookup, pre-top-k filters…). Required capabilities (`RETAIN` / `RECALL` / `SCOPED_ERASE`) are validated at startup; a missing optional one degrades visibly (no `HISTORY_PURGE` caps the erase tier at `logical`). An engine registry (`memory/backends/registry.py`) maps `MEMORY_ENGINE` to an adapter factory; two adapters ship with the package — `mem0` (the default: Mem0 Library + Milvus) and `hindsight` (Hindsight HTTP API). Unknown engine names fail at assembly/startup instead of falling back. |
| **Degradation is data, not a log line** | Every recall carries `degraded` + `degradation_reasons`; the admin console reads the same `/health/detail` and L3 queue status the service exposes. |
| **Mutation-tested suite** | `make check` runs a mutation audit over the domain and evaluation baselines, not just coverage. A suite that passes everything still gets checked for whether it would catch a change. |

### What governance does, and where it stops

The governance **contract** is the service's, and it does not change when the engine does.
The governance **strength** is a function of the selected engine's declared capabilities —
and the service says so out loud instead of pretending otherwise.

| Engine capability | Present | Missing |
| --- | --- | --- |
| `RETRIEVE_FILTERS_BEFORE_TOPK` | Admission filters are pushed into the retrieval query — unauthorized records never consume a top-k slot. | Admission degrades to "retrieve then trim": unauthorized records **can** occupy top-k slots, so a recall may return fewer usable items. Reported as `degraded` with `engine_admission_filter_unsupported`. |
| `HISTORY_PURGE` | The engine can clear its own extraction history and raw messages. | The erase tier is capped at `logical` and the residual location is named in the proof. `physical` is never claimed. |
| `CALLER_EXTRACTION` | Thinkback can own the extraction step and run its attribution check on the result. | `extraction_mode=own` is refused at startup rather than silently handing caller-extracted facts to an engine that would re-extract them. |

The two bundled engines are **not equivalent in strength**: the default `mem0` adapter
declares all three; `hindsight` now supports `RETRIEVE_FILTERS_BEFORE_TOPK` (mapped through
item-level tags and `tag_groups` in SQL before top-k, B3) but still lacks `HISTORY_PURGE`
and `CALLER_EXTRACTION`, so erase tier and `extraction_mode=own` still degrade visibly. Check
what a given deployment actually gets with `GET /v2/memory/l3/background-status` and the
`degradation_reasons` on every recall.

Also worth stating plainly: the vector store is still Milvus-bound in the default adapter
(ADR-0019 is `partially implemented`), and `retention` and `decay` ship **off** — they are
policy decisions, and turning them on by default would delete enterprise data on someone
else's schedule. The `admission` layer is different: a **fresh deployment turns it on by
default** (pre-retrieval admission + no-identity rejection), while an **existing
deployment keeps it off** until an operator explicitly opts in with
`thinkback-admin migrate-admission --yes`. Either way, enabling it also requires a
trusted identity source, otherwise the service refuses to start (ADR-0033, ADR-0037).

### We don't compete on agent-memory capability leaderboards

Thinkback evaluates **governance** dimensions: whether memories can be verified,
deleted, and attributed to a concrete defect. Capability-benchmark scores —
LongMemEval, MemoryAgentBench, GateMem MGS — are **not our positioning
evidence**: we claim no lead on them, and no MGS-derived number appears in any
of our materials.

That is a trade-off, not an evasion: a comparable capability score requires
pinning the same reader, judge, prompts and checkpoint set, which means
maintaining an evaluation stack in lockstep with upstream. What we need to
prove — governance that is verifiable, failures that are attributable — does
not require that.

We have run the GateMem **official** runner against a real stack across all
four domains. What that artifact shows is that the governance dimensions are
reproducible and auditable — not that we lead on capability. Those four
domain numbers were each produced at **their own then-current HEAD, and none
of them represents the current HEAD**; their applicability is recorded in the
[four-domain evaluation record](docs/research/2026-12-22-gatemem-real-stack-evaluation.md)
§6.6 and in [ADR-0034](docs/adr/0034-benchmark-stance-governance-only.md).

<table>
<tr>
<td width="50%" valign="top">

**Idempotent by construction**

The `event_id` (which becomes the round id) is the idempotency anchor, and an `Idempotency-Key` header replays the same response body for 24 hours. Send the same event twice, get the same result.

</td>
<td width="50%" valign="top">

**HTTP and gRPC, one schema**

Pydantic models are the single source of truth. Pick either protocol; `mypy --strict` covers the whole chain.

</td>
</tr>
<tr>
<td width="50%" valign="top">

**An admin console you can use**

React 19 console: inspect every memory, follow every task, delete, update or rebuild on demand, with a ⌘K command palette and full keyboard navigation.

</td>
<td width="50%" valign="top">

**Built on open source, and not tied to one engine**

PostgreSQL, Milvus and the default L3 adapter (Mem0) are all open source, and the L3 engine
is selectable through `MEMORY_ENGINE` — the package also ships a `hindsight` adapter.
Kubernetes-native, with liveness and readiness probes plus Prometheus metrics.

</td>
</tr>
</table>

### Also in the box

| Area | What you get |
| --- | --- |
| **Memory model** | Three layers (L1 / L2 / L3) with bi-temporal validity (`valid_at` / `invalid_at`). Superseding a fact keeps its history |
| **Lifecycle** | Index state machine `ACTIVE` / `DELETED` / `SUPERSEDED` / `SUPPRESSED`, decoupled from backend storage state |
| **Reliability** | Task state machine, optimistic locking (`row_version`), 5-attempt retry budget, dead-letter queue, orphan task reclamation on cold start |
| **Governance** | Scoped delete (`MEMORY` / `SESSION` / `ALL`) with tombstones, plus an append-only admin audit trail on a **hash chain** (ADR-0036): each entry carries the previous entry's hash, and the chain head can be anchored outside the database with an HMAC signature so a rewritten chain is detectable |
| **Type profiles** | `profiles/` defines source roles, conflict policy, retention, classification and a versioned extraction prompt *per memory type* — and reports each type's policy at runtime over `GET /v2/memory/types` |
| **Integration** | HTTP, gRPC and an MCP server (6 tools). Rate limiting per caller (600 req/min, burst 50) with an IP ceiling behind it, `Idempotency-Key` with a 24h replay cache |
| **Operations** | K8s manifests, Alembic migrations, Prometheus metrics, deterministic test suite |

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

Writes flow downward: L1 lands, then L2 updates, then L3 extraction is queued. Deletes
propagate the same way and leave tombstones, so an erased round cannot be rewritten.

<img src="assets/architecture.svg" alt="Thinkback architecture" width="100%">

### Request flow

```
POST /v2/memory/events
  → idempotency check (event_id fingerprint / Idempotency-Key)
  → L1 write to journal
  → L2 update session summary
  → queue L3 extraction task (async)
  → return task_id

POST /v2/memory/recall
  → resolve admission context (requester identity)
  → L1 / L2 / L3 queried with the admission filter pushed into the query
  → merge, rank, deduplicate
  → return memories + suggested_action + filtered_out + degraded
```

L3 extraction is asynchronous: the write returns `status="accepted"` and you poll
`GET /v2/memory/tasks/{task_id}` for the terminal state. Recall is synchronous, with the
LLM and the vector store on that path, so its latency is set by your endpoints.

### Admission: filtering before retrieval, not after

Admission is off by default, because existing deployments have no audience labels and
turning it on would look like every memory disappeared. Enable it with
`MEMORY_ADMISSION_ENABLED=true`, then write a visibility label with each event and pass
the requester at recall time:

| Side | Field | Values |
| --- | --- | --- |
| Write | `access_grant.visibility` | `private` / `group` / `public` |
| Write | `access_grant.owner_id` | owner for `private` |
| Write | `access_grant.group_id` | group for `group` |
| Write | `access_grant.redact` | `true` = visible but detail-limited |
| Recall | `requester.requester_id` | who is asking |
| Recall | `requester.group_ids` | groups they belong to |

Two hard rules exist so admission cannot fail open:

- **No identity ⇒ refusal.** With the layer on, a recall without `requester` returns
  empty items, `suggested_action: refuse`, `degraded`, and never reaches the engine.
- **No label ⇒ invisible.** Memories written before labelling carry no audience token and
  are visible to nobody. Each round's audience is also narrowed across the L2 summary by
  intersection — an unlabelled round in a session makes the whole summary unlabelled.

<img src="assets/rule.svg" alt="" width="100%">

## 03 · Quickstart

### Run the service

Requires Python 3.12+, PostgreSQL and Milvus (Milvus is the default `mem0` adapter's vector store).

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

`event_id` is the idempotency anchor and must be globally unique. In async mode the
response is `status="accepted"`; poll the returned `task_id` for the terminal state.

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

The response carries `suggested_action` (`answer` / `answer_redacted` / `refuse` /
`no_memory`), `filtered_out`, `degraded` and `degradation_reasons`. The action is a
recommendation: what to finally say is a business judgement only the caller can make.

### Gate recall by identity

Add a visibility label at write time, then pass the requester at recall time. With
`MEMORY_ADMISSION_ENABLED=true`, the same query returns a different answer for a
different requester.

```bash
curl -X POST http://localhost:7002/v2/memory/events \
  -H "Content-Type: application/json" \
  -d '{
    "request_id": "req_002",
    "user_id": "u_8421",
    "session_id": "s_001",
    "event": {
      "event_id": "e_002",
      "source": "chat_round",
      "role": "user",
      "payload": "My on-call rotation is every third week.",
      "occurred_at": "2026-10-27T08:05:00Z"
    },
    "namespace": "thinkback",
    "access_grant": { "visibility": "private", "owner_id": "u_8421" }
  }'

curl -X POST http://localhost:7002/v2/memory/recall \
  -H "Content-Type: application/json" \
  -d '{
    "user_id": "u_8421",
    "session_id": "s_001",
    "query": "How often is the on-call rotation?",
    "requester": { "requester_id": "u_8421" },
    "namespace": "thinkback"
  }'
```

Ask as a different `requester_id` and the private memory is filtered out: `items` is
empty, `suggested_action` is `refuse`, and `filtered_out` is a non-zero count of what was
blocked — a count, never the content.

### Read the erase proof

`POST /v2/memory/erase` returns `erase_tier` and `erase_proof` once the erase completes.
The shape of a real response (`MEMORY` scope, default `mem0` adapter example):

```json
{
  "erase_tier": {
    "tier": "backup_expiry",
    "residual_locations": ["backups"],
    "verified": true,
    "engine_rows_purged": 3
  },
  "erase_proof": {
    "content_digests": [
      { "location": "vector_store", "digest": "<salt>:<hmac>" },
      { "location": "l1_round", "digest": "<salt>:<hmac>" }
    ],
    "scans": [
      { "location": "vector_store",                     "outcome": "not_found",     "residual_count": 0 },
      { "location": "engine_history",                   "outcome": "not_found",     "residual_count": 0 },
      { "location": "local_index",                      "outcome": "not_found",     "residual_count": 0 },
      { "location": "backups",                          "outcome": "not_scannable", "residual_count": 0 },
      { "location": "engine_messages_other_sessions",   "outcome": "not_found",     "residual_count": 0 },
      { "location": "engine_sibling_facts",             "outcome": "not_found",     "residual_count": 0 }
    ],
    "residual_locations": ["backups"],
    "tier": "backup_expiry"
  }
}
```

`tier` says how far the erase got; `residual_locations` says where the text may still be.
Both come from the same vocabulary, so the two can never contradict each other.

**What is honest about it, and what is still missing:**

- Digests are salted per location — the salt is in the proof, so a verifier can recompute
the digest against the original text without the proof leaking the text.
- A scan verdict is `not_found` / `found` / `not_scannable`. "Could not look" is a distinct
state, never folded into "not there" — backups are always reported as `not_scannable`
rather than assumed clean.
- `logical` is the ceiling when a controllable location may still hold text or the engine
can't purge its history; otherwise the erase lands at `backup_expiry` — or at
`processing_stopped` when the deployment explicitly declares it has stopped processing
the content while keeping the bytes. `residual_locations` is never empty on a fully
successful erase (backups are outside the service's control), so `physical` is only
reachable if a backup scan ever reports clean, which no scanner does today.
- `verified_at` / `verified_method` are filled for real (verification time + method), and
`attestation_level` is `service_attested` — it says plainly that this is the service
vouching for itself, not a third-party check. Independent verification is a separate
step: `thinkback-verify-erase` (ADR-0024) re-checks a proof against the stores directly
— without starting the service and without trusting the service's own scan verdicts —
and reports its own conclusion (exit 0 = clean, 1 = residue found, 2 = could not verify).

### Integrating a business system

The full contract is in [docs/API.md](docs/API.md). HTTP/gRPC examples in
[docs/SDK.md](docs/SDK.md), the gRPC contract in [docs/GRPC.md](docs/GRPC.md), MCP
integration in [docs/MCP.md](docs/MCP.md).

<img src="assets/rule.svg" alt="" width="100%">

## 04 · Admin console

Eight pages covering the full path from system health down to verifying a single memory.
The [screenshot tour](#what-it-looks-like) shows the current interface.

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

Delete, update and rebuild. A global delete requires retyping the `user_id` to confirm, and admin actions append an audit row (best-effort — a write failure increments a metric and does not block the action).

</td>
</tr>
<tr>
<td width="50%" valign="top">

**Audit**

A timeline view, filterable by action, expandable to the detail JSON. Read-only in the UI. Each entry links to the previous one by hash (ADR-0036); verify the chain with `GET /admin/api/audit/verify` or `thinkback-verify-audit`.

</td>
<td width="50%" valign="top">

**Config**

A read-only view of runtime configuration with sensitive values masked. Searchable in English and Chinese, with aliases.

</td>
</tr>
</table>

<table>
<tr>
<td width="50%" valign="top">

**Integration**

Lists the current API contract and error codes as a reference for the team wiring
Thinkback in.

</td>
<td width="50%" valign="top">

**Memory graph**

One page of memories laid out as a force-directed graph by user, conflict slot and source session; click a node to see what it connects to. Sampled from the most recent page (at most 200), with edges only from fields the items already carry.

</td>
</tr>
</table>

The eight pages are Overview, Memories, Graph, Tasks, Govern, Audit, Config and Integration.
Integration is a reference sheet rather than a control surface.

<img src="assets/rule.svg" alt="" width="100%">

## 05 · Operating it

### Performance

Real-stack k6 load test (2026-10-28 report, 4 concurrent, mem0 2.2.1, single replica): 168/168 checks passed, `http_req_failed = 0.00%`. **These numbers predate the admission layer and the engine-port switch** — treat them as a dated baseline, not as a current-HEAD measurement.

| Load | p95 | Gate threshold |
| --- | --- | --- |
| `POST /v2/memory/events` | 178 ms | 1000 ms |
| `POST /v2/memory/recall` | 198 ms | 500 ms |

L3 extraction runs asynchronously, so end-to-end latency is dominated by the LLM and
embedding endpoints you configure.

<img src="assets/performance.svg" alt="p95 latency comparison" width="100%">

### Configuration

All runtime configuration comes from environment variables. The complete list is in [`.env.example`](.env.example): copy it to `.env` and fill in the values. How to manage configuration and credentials, and why a misspelled variable name fails silently, is covered in [docs/CONFIGURATION.md](docs/CONFIGURATION.md).

Switches that are **off by default** and change behaviour when turned on:

| Variable | Default | Effect when enabled |
| --- | --- | --- |
| `MEMORY_ADMISSION_ENABLED` | `false` | Enforces identity-gated recall (ADR-0022). Requires `access_grant` at write time and `requester` at recall time |
| `TRUSTED_USER_HEADER` | empty | Validates that a caller's `user_id` matches a gateway-injected header; missing or mismatched header returns 403 on `/v2/memory/*`. Health probes and the network-protected admin surface are exempt |
| `TRUSTED_REQUESTER_HEADER` + `TRUSTED_GROUPS_HEADER` | empty | On recall, reject caller-claimed requester or group IDs that differ from gateway-injected values; both settings are required together. The gateway authenticates them; Thinkback does not |
| `MEMORY_RETENTION_ENABLED` | `false` | Deletes memories past their `expires_at` + 7-day grace period (needs a scheduler) |
| `MEMORY_DECAY_ENABLED` | `false` | Suppresses long-tail memories that are both older than 90 days and not recalled in the last 60 days |

### Project layout

```
src/thinkback/
├── api/           FastAPI routers (business /v2/memory, admin /admin/api)
├── domain/        Entities, enums, type registry, admission, erase proof, engine port
├── infra/         Configuration, database, models, milvus
├── memory/        MemoryService, repositories, extraction, backends (registry + engine adapters)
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

#### Dependency version floors

This project uses its own `.venv` (`uv run` / `uv.lock`), so it is **not** exposed to
the shared system Python that the other liaohe projects install into. That isolation is
the primary defence: `uv.lock` pins exact versions and `uv run` resolves inside this
project's virtualenv.

A second line of defence exists for the shared environment on this machine:
`~/.config/pip/constraints.txt` sets version floors that `pip` enforces via
`PIP_CONSTRAINT` (set in `~/.zprofile`). It refuses a downgrade with
`ResolutionImpossible` instead of silently installing an older release. Current
floors:

| Package | Floor | Why |
|---|---|---|
| `pydantic-settings` | `>=2.13.1` | Config-source resolution changed around 2.13; environment-variable overrides stop taking effect below it |
| `sqlalchemy` | `>=2.0.49` | Fixes an asyncpg connection-pool issue that shows up as intermittent disconnects on long-lived connections |
| `alembic` | `>=1.18.4` | Migration APIs used by this schema were added in the 1.18 line |

These floors apply to `pip` inside the shared environment, **not** to this project's
`.venv` — `PIP_CONSTRAINT` is not visible from inside a virtualenv. This project's own
CVE gate (`make audit`, run in CI as `supply-chain-audit`) scans the tree resolved from
`uv.lock`, so the virtualenv is already pinned independently. The shared-environment
floors matter for the other projects that do install into that environment, and for
keeping the two in step.

The rule for adding a floor: at least two projects must declare the package
independently, the intersection of their declared specifiers must be non-empty and
contain the currently installed version, and only a lower bound (`>=`) may be
pinned — never `==`, which would lock every other project out of upgrading.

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
| POST | `/v2/memory/events` | Write one raw event (`event_id` is the idempotency anchor; optional `access_grant`) |
| POST | `/v2/memory/recall` | Recall L1 / L2 / L3 memory (optional `requester`), returning action + degradation status |
| POST | `/v2/memory/update` | Edit a single ACTIVE long-term memory |
| POST | `/v2/memory/delete` | Delete by single memory / session / whole user |
| POST | `/v2/memory/suppress` | Logical takedown, no longer recallable |
| POST | `/v2/memory/erase` | Erase L1 / L2 / L3 rows and the backend record (vector deletion is logical — physical reclaim needs compaction), returning `erase_tier` + `erase_proof` |
| GET | `/v2/memory/types` | List registered memory types and their policies |
| GET | `/v2/memory/items` | List long-term memories (`user_id` required) |
| GET | `/v2/memory/items/{memory_id}` | Single long-term memory detail |
| GET | `/v2/memory/tasks/{task_id}` | Query a background task's terminal state (`user_id` + `namespace` scoped) |
| GET | `/v2/memory/export` | Export a memory lineage report: per-memory salted digests, policy versions, retention policy and erase proofs, verifiable offline |
| GET | `/v2/memory/l3/background-status` | L3 background write queue status |

The admin plane `/admin/api/*` has 12 endpoints, listed in [docs/API.md](docs/API.md).
Health endpoints: `/health` (basic status / version / environment), `/health/live`, `/health/ready`, `/health/metrics`.

### FAQ

<details>
<summary><b>Why not just wire up Mem0 directly?</b></summary>

Mem0 is the default L3 engine adapter, not a complete service. Thinkback adds the L1 / L2 layers, bi-temporal validity, scoped delete with tombstones, the task state machine, audit trail, the admission layer, the erase proof and the admin console. You can also point `MEMORY_ENGINE` at the other bundled adapter (`hindsight`, which talks to a Hindsight HTTP service) or at any engine you register; L1/L2 and the governance contract stay the same.

</details>

<details>
<summary><b>How do I swap the L3 engine?</b></summary>

Implement the `MemoryEngine` port (`src/thinkback/domain/engine.py`) and declare capabilities in `EngineCapabilities`, then register an `EngineFactory` in `src/thinkback/memory/backends/registry.py` and set `MEMORY_ENGINE=<name>`. The registry ships with two adapters — `mem0` (the default: Mem0 Library + Milvus) and `hindsight` (Hindsight HTTP API) — and picks one with `MEMORY_ENGINE`. Unregistered names fail at assembly/startup; there is no silent fallback.

</details>

<details>
<summary><b>Why no authentication on an internal deployment?</b></summary>

The trust boundary is the network boundary. The service assumes callers sit on a controlled internal network (Kubernetes NetworkPolicy default-deny, no public exposure). The admin plane can delete every memory of any user, so the network boundary has to hold it. When you need per-identity isolation inside that network, turn on `MEMORY_ADMISSION_ENABLED` and pass `requester` — that is a different question from authenticating the caller.

**That assumption breaks in the plugin shape.** If a caller you do not control can reach the service — someone else's assistant, a partner integration — the network boundary no longer holds: every caller can read and write any `user_id`, because `user_id` in the request body is caller-supplied and unverified. `namespace` does not stop this; it is a caller-supplied label, not a security boundary.

| Shape | Test | Requirement |
| --- | --- | --- |
| Internal (self-hosted) | Every caller that can reach the service is one you control | `TRUSTED_USER_HEADER` may stay empty — the network boundary is the trust boundary |
| Plugin (other people's assistants connect) | A caller you do not control can reach the service | `TRUSTED_USER_HEADER` **must** be set, plus both ADR-0030 requester headers |

The test is not "am I on an internal network" but "can a caller I do not control reach the service". See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md#deployment-shapes-internal-vs-plugin) and [ADR-0031](docs/adr/0031-trusted-identity-default-policy.md).

**Enabling `MEMORY_ADMISSION_ENABLED` is a hard requirement**: an enabled admission layer requires `TRUSTED_REQUESTER_HEADER` + `TRUSTED_GROUPS_HEADER`, or the service **fails to start** (not a runtime degradation). Without a trusted identity source the `requester` can only come from the request body — any caller can claim another requester's id and read their private memories. That state is worse than leaving admission off: it manufactures false confidence. See [ADR-0033](docs/adr/0033-admission-default-policy.md).

</details>

<details>
<summary><b>What does <code>refuse</code> vs <code>no_memory</code> mean?</b></summary>

`refuse` means the memory exists and the requester may not see it. `no_memory` means nothing relevant exists. Keep them separate: answering "I have no memory of that" when the truth is "I know but you can't see it" is a lie the user cannot detect. When you refuse, do not restate the protected content — see [docs/API.md](docs/API.md).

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

The business plane buckets per caller — the `namespace` + `user_id` this request is for — at 600 requests/minute with burst 50, and keeps a per-peer-IP ceiling behind that so rotating the bucket key does not escape it. Over the limit returns 429 (TB-1007) with a `Retry-After` header.

</details>

<details>
<summary><b>Is Thinkback GDPR / PIPL compliant?</b></summary>

No, and it does not claim to be. Regulations require erasing the data or stopping its processing; they do not require a third-party-verifiable erase proof. Thinkback implements erasure with five declared tiers and can tell you which storage locations still hold the text. A "stop processing, keep only storage" state is documented in [ADR-0026](docs/adr/0026-processing-stopped-erase-state.md) and is **partially implemented** — the explicit stop marker, recall/decay/conflict filtering and the proof fields are in place, but full derived-path coverage and independent verification still need work, so it is marked `partially implemented` — do not rely on it as a complete capability.

</details>

### Documentation

| Document | Contents |
| --- | --- |
| [docs/API.md](docs/API.md) | API contract, error codes, idempotency semantics, admission & action semantics |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Three-layer design, state machines, repositories |
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md) | Environment variable list and credential management |
| [docs/SDK.md](docs/SDK.md) | HTTP / gRPC client examples |
| [docs/GRPC.md](docs/GRPC.md) | gRPC contract |
| [docs/MCP.md](docs/MCP.md) | MCP server integration |
| [docs/RUNBOOK.md](docs/RUNBOOK.md) | Operations manual, real-stack gates |
| [docs/GOVERNANCE_BENCHMARK_REPRODUCIBILITY.md](docs/GOVERNANCE_BENCHMARK_REPRODUCIBILITY.md) | How a third party independently reproduces the governance evaluation |
| [docs/ROADMAP.md](docs/ROADMAP.md) | Roadmap |
| [docs/specs/2026-10-26-thinkback-memory-plugin-design.md](docs/specs/2026-10-26-thinkback-memory-plugin-design.md) | Memory design spec and next-steps task plan (§15) |
| [docs/adr/](docs/adr/) | 35 architecture decision records, each stating the decision, the reason and the cost |

### Community

- [Report a bug](.github/ISSUE_TEMPLATE/bug_report.md)
- [Request a feature](.github/ISSUE_TEMPLATE/feature_request.md)
- [Contributing guide](CONTRIBUTING.md)

### Acknowledgments

The default long-term memory engine adapter is built on [Mem0](https://github.com/mem0ai/mem0); vector storage is [Milvus](https://milvus.io). The second bundled adapter talks to a [Hindsight](https://github.com/hindsightai/hindsight) HTTP service. The L3 engine port and registry are Thinkback's own.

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

[Issues](https://github.com/mcgrapeng/thinkback/issues) · [Releases](https://github.com/mcgrapeng/thinkback/releases) · [Chinese](README.zh-CN.md)

</div>
