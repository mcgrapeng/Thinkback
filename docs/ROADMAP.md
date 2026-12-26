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
- Admin dashboard (React 19, 7 pages, Cmd-K, keyboard nav, URL deep links)
- Internal-network deployment: no API key on the business surface, per-client-IP rate limit, `Idempotency-Key` replay safety
- Namespace-scoped memory with per-type profiles (admission, retention, TTL) in `profiles/`
- K8s-native liveness/readiness probes, Prometheus metrics, Alembic migrations
- 473 tests (172 backend, 301 frontend) — stale snapshot, not the count at the v0.1.0 tag: the pytest baseline was already 3369 at that tag. The backend suite is 3946 today (`tests/eval/pytest_baseline.json`); the frontend count above is unverified.

## v1.1 (In Progress)

- **Webhook event delivery** — `memory.extracted`, `memory.superseded`, `memory.deleted`, `task.completed`
- **Python SDK** (`thinkback-py`) — type-safe client with retry + idempotency

## v1.2 (Planned)

- **TypeScript SDK** (`@thinkback/sdk`) — browser + Node.js client
- **Tenant isolation** — per-tenant quotas, scoped admin views (today the isolation unit is `namespace`, not a tenant)
- **SSO integration** — OAuth2 / OIDC for admin dashboard
- **Memory graph view** — visualize linked memories in the admin dashboard
- **Batch operations** — bulk delete / export / import memories

## Future

- **Memory decay rules** — configurable decay policies per memory type
- **A/B testing harness** — compare extraction prompt variants
- **Audit export** — CSV / JSON export for compliance
- **Grafana dashboard** — pre-built metrics dashboard for ops teams

## Vote

Open an [issue](../.github/ISSUE_TEMPLATE/feature_request.md) with the `[Feature]` prefix, and we'll review + prioritize based on community feedback.
