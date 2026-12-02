# High-Level Design (HLD) — Ops Control Tower — Laney SPC Line Monitor & Custody-Chain Tracer

A dual-plane physical operations control tower combining Laney sigma-Z Statistical Process Control (Western Electric Rules 1/2/3/5 + stoppage detection) with C0-C4 chain-of-custody item tracing and an append-only 1101-1108 SQLite case ledger.

## 1. System Topology

```mermaid
flowchart LR
    WH[("Warehouse Events")] --> SPC["Laney sigma-Z + WE Rules (line_events.py)"]
    WH --> Cust["C0-C4 Custody Tracer (missing_tubes.py)"]
    Cust --> Sync["Idempotent Sync + Bag Grace"]
    Sync --> DB[("Append-Only SQLite 1101-1108 (case_store.py)")]
```

## 2. Architectural Decisions and Rejected Alternatives

| Decision | Why It Holds | Rejected Alternative |
|---|---|---|
| Laney `sigma-Z` scaling over textbook Shewhart X-bar | Prevents high-volume `sqrt(n)` shrinkage from turning routine batching noise into constant 3-sigma pages. | Static unscaled 3-sigma thresholds |
| Append-only `case_event` table with SQLite `RAISE(ABORT)` triggers | Guarantees full auditability of every automated and human transition (`1101..1108`) with zero mutable state columns. | In-place `UPDATE cases SET status=...` |
| Mandatory 7-value `CAUSES` enum on `1107`/`1108` | Forces structured operational learning on every lost or false-alarm case. | Free-text closing comments that cannot be aggregated |

## 3. Data Flow and Failure Boundaries

1. **Configuration Boundary:** Startup validates `.env` variables and declarative config schemas before accepting traffic or running scheduled jobs.
2. **Adapter Boundary:** External services (databases, chat channels, HRMS, warehouses, or LLM providers) sit behind explicit adapter modules so failures stay isolated and testable with local mocks.
3. **Observability and Audit:** State transitions and job executions emit structured logs and deterministic status records rather than mutating state silently.

## 4. Scaling Notes

- **1x to 10x load:** Single-node Docker Compose or process supervisor handles standard team workloads with indexed database queries and bounded worker concurrency.
- **First bottleneck at 10x+:** High-frequency webhook or batch ingestion queues; mitigate by separating the stateless HTTP receiver from background worker processes sharing Redis or PostgreSQL locks.
