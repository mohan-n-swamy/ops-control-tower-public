# Product Requirements Document — Ops Control Tower — Laney SPC Line Monitor & Custody-Chain Tracer

A dual-plane physical operations control tower combining Laney sigma-Z Statistical Process Control (Western Electric Rules 1/2/3/5 + stoppage detection) with C0-C4 chain-of-custody item tracing and an append-only 1101-1108 SQLite case ledger.

## 1. Problem

Multi-site labs, fulfillment networks, and hub-and-spoke couriers suffer from two opposite failure modes: standard 3-sigma dashboards drown operators in false alarms on high-volume lines, while physical items lost between field collection, relay hubs, and destination front desks go unnoticed until customer SLAs breach.

## 2. Users and Jobs-to-be-Done

| Persona | Job-to-be-Done |
|---|---|
| Network Control-Room Operator | Act on real line slowdowns/stoppages and call the exact last custodian (`C0..C4`) while an overdue item is still recoverable |
| Plant / Lab Director | Review merged slowdown/stoppage episodes and structured 7-cause loss breakdowns (`left_behind`, `sent_later`, `damaged`, `not_drawn`) |
| Operations Data Engineer | Point SQL queries at your Snowflake/Postgres warehouse and run zero-dependency SQLite case state transitions |

## 3. Core Capabilities

- 28-day hour-of-day baseline + Laney `sigma-Z` over-dispersion adjustment + Western Electric Rules 1, 2, 3, and 5 (`src/lab/line_events.py`).
- Queue-aware stoppage detector (`results_out < 0.5 * weekday_hour_median` while `inflow > outflow`) with 2-hour event coalescing.
- C0–C4 chain-of-custody locator (`src/tracer/missing_tubes.py`) ranking most-likely custodians from scan timestamps.
- Sister-item bag-arrival grace (`TOWER_CENTRE_GRACE_MIN=60`) and front-desk accession allowance (`TOWER_ACCESSION_MIN=30`).
- Append-only SQLite case state machine (`1101..1108` in `src/tracer/case_store.py`) enforcing `BEFORE UPDATE`/`DELETE` triggers and mandatory terminal cause codes.

## 4. Configurable Inputs

Adopters configure the system for their own organization without editing core application logic:

| Variable | Default / Example | Purpose |
|---|---|---|
| `SNOWFLAKE_ACCOUNT` | `example-account` | Snowflake account identifier for live warehouse queries |
| `SNOWFLAKE_PAT` | `replace-with-readonly-pat` | Programmatic access token for read-only warehouse queries |
| `SNOWFLAKE_WAREHOUSE` | `ANALYTICS_READONLY_WH` | Read-only compute warehouse name |
| `SNOWFLAKE_ROLE` | `ANALYST_READONLY_ROLE` | Read-only database role |
| `TOWER_CASE_DB` | `./data/request-cases.db` | Path to the append-only SQLite custody case database |
| `TOWER_PAGE_H` | `6` | Hours after collection at which a watch case escalates to `1102 Missing` |
| `TOWER_CENTRE_GRACE_MIN` | `60` | Minutes after a sister item arrives before an un-scanned sibling is flagged left-behind |
| `TOWER_ACCESSION_MIN` | `30` | Minutes allowed between front-desk drop scan and lab/warehouse accession |

## 5. Phasing and Stability Exit Criteria

1. **Phase 1 (Local Synthetic Run):** Clone the repository, copy `.env.example` to `.env`, and run the quickstart commands against synthetic seed data. Exit criterion: smoke checks pass with zero external credentials.
2. **Phase 2 (Read-Only Shadow Wiring):** Connect read-only credentials or webhook listeners in shadow/dry-run mode. Exit criterion: 100 consecutive events or queries reconcile cleanly against source records.
3. **Phase 3 (Production Cutover):** Enable live writes, alerts, or routing behind bounded retry and idempotency guards.

## 6. Non-Goals

- Shipping organization-specific business rules hardcoded in application source.
- Storing credentials, personal customer records, or tenant URLs inside version control.
- Replacing deterministic validation or arithmetic with unconstrained model prompts.
