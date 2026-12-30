# Roadmap

Thinkback v0.1.0 is the first public release. The roadmap is a living document — vote on issues and we'll prioritize accordingly.

## v0.1.0 (Shipped)

- Three-layer memory model (L1 Round Journal / L2 Session Summary / L3 Long-term Memory)
- Bitemporal validity (`valid_at` / `invalid_at`)
- Business index state machine (`ACTIVE` / `DELETED` / `SUPERSEDED` / `SUPPRESSED`)
- HTTP + gRPC with shared Pydantic schema (24 endpoints: 12 on the business plane, 12 on the admin plane)
- Idempotent writes via `request_id` / `round_id` fingerprints
- Explicit `degraded=True` signal with `degradation_reasons`
- Scoped deletes (`MEMORY` / `SESSION` / `ALL`) with tombstones
- Admin dashboard (React 19, 8 pages, Cmd-K, keyboard nav, URL deep links)
- Internal-network deployment: no API key on the business surface, per-client-IP rate limit, `Idempotency-Key` replay safety
- Namespace-scoped memory with per-type profiles (admission, retention, TTL) in `profiles/`
- K8s-native liveness/readiness probes, Prometheus metrics, Alembic migrations
- 473 tests (172 backend, 301 frontend) — stale snapshot, not the count at the v0.1.0 tag: the pytest baseline was already 3369 at that tag. The backend suite is 3946 today (`tests/eval/pytest_baseline.json`); the frontend count above is unverified.

## v1.1 (In Progress)

- **Webhook event delivery** — `memory.extracted`, `memory.superseded`, `memory.deleted`, `task.completed`
- **Python SDK** (`thinkback-py`) — type-safe client with retry + idempotency
- **Memory graph view** — shipped: the admin console's Graph page lays out one page of
  memories by user, conflict slot and source session (sampled, at most 200 per view).

## v1.2 (Planned)

- **TypeScript SDK** (`@thinkback/sdk`) — browser + Node.js client
- **Tenant isolation** — per-tenant quotas, scoped admin views (today the isolation unit is `namespace`, not a tenant)
- **SSO integration** — OAuth2 / OIDC for admin dashboard
- **Batch operations** — bulk delete / export / import memories

## Future

- **Memory decay rules** — configurable decay policies per memory type
- **A/B testing harness** — compare extraction prompt variants
- **Audit export** — CSV / JSON export for compliance
- **Grafana dashboard** — pre-built metrics dashboard for ops teams

## Next milestones (2026-12-28)

Positioning: **a pluggable memory service for enterprise AI assistants.** Thinkback turns
assistant events into recallable memory across three layers — raw rounds (L1), session context
(L2), durable facts (L3) — and the L3 engine is swappable through `MEMORY_ENGINE` (registry:
`src/thinkback/memory/backends/registry.py`, default `mem0`, with `hindsight` as the second
bundled adapter). Governance
(admission, retention, erase with per-location proof, append-only audit) stays in the service
layer and does not move with the engine; governance *strength* varies with the selected
engine's declared capabilities — see the capability table in the README. The engine is swappable; the vector store is not
(ADR-0019 is `partially implemented`), and the two bundled adapters are not equivalent.

1. **P0 · Second engine adapter (in progress).** Land a `MemoryEngine` adapter beyond the
   default `mem0` (required: `RETAIN`, `RECALL`, `SCOPED_ERASE`; optional capabilities
   declare themselves and degrade visibly). Generalize the mem0-bound erase scanner and
   `thinkback-verify-erase`; align the verifier's default collection with the service
   default; declare `HYBRID_KEYWORD_SEARCH` on the mem0 adapter; include
   `processing_stopped` in `EraseTier`.
2. **P0 · Keep one positioning line everywhere.** Wrap the consistency pass over README
   (EN/ZH), spec, ARCHITECTURE, DEPLOYMENT and k8s docs so mem0 is always described as the
   default adapter, never the fixed engine; keep the honest boundaries (no compliance claim,
   no GateMem ranking claim, `physical` unreachable today, `processing_stopped` partial).
3. **P1 · Admission and trusted-identity defaults.** Decide (ADR) whether new deployment
   profiles default `MEMORY_ADMISSION_ENABLED=true` with trusted gateway headers, and keep
   existing deployments unchanged; document the migration for unlabelled memories and add
   end-to-end coverage for fail-closed recall, `answer_redacted`, and `filtered_out`.
4. **P2 · Decide the benchmark stance.** ~~Either publish a reproducible LongMemEval /
   MemoryAgentBench subset with harness, judge, predictions and manifest, or state that
   Thinkback does not compete on agent-memory capability rankings and evaluates governance
   dimensions only; add a head-SHA applicability note for the GateMem four-domain numbers.~~
   **Decided in ADR-0034: path B.** Thinkback does not compete on agent-memory capability
   rankings; it evaluates governance dimensions only. The GateMem four-domain numbers are
   permanently annotated with their applicability (each ran at its own then-current HEAD,
   none represents the current HEAD, two of the four head SHAs no longer exist in the
   repository) rather than re-run. A drift guard rejects capability-leadership claims and
   MGS numbers in outward-facing documents.

Detailed task breakdown: `docs/specs/2026-10-26-thinkback-memory-plugin-design.md` §15.

## Vote

Open an [issue](../.github/ISSUE_TEMPLATE/feature_request.md) with the `[Feature]` prefix, and we'll review + prioritize based on community feedback.
