# Low-Level Design (LLD) & Operations Runbook — Ops Control Tower — Laney SPC Line Monitor & Custody-Chain Tracer

This document defines the module responsibilities, environment contract, and operational procedures for `ops-control-tower-public`.

## 1. Module and File Inventory

| Path | Responsibility |
|---|---|
| `src/lab/line_events.py` | 28-day hourly baseline builder, Laney `sigma-Z` calculator, WE Rules 1/2/3/5, and stoppage detector |
| `src/tracer/missing_tubes.py` | Custody SQL template and `custody()` C0–C4 custodian ranker |
| `src/tracer/case_store.py` | Append-only SQLite `1101..1108` state machine, bag grouping, and CLI (`sync`, `list`, `move`) |
| `bin/tower-demo.py` | Zero-credential simulation script exercising both planes end-to-end |

## 2. Environment Variable Contract

| Variable | Default / Example | Required | Description |
|---|---|---|---|
| `SNOWFLAKE_ACCOUNT` | `example-account` | Yes | Snowflake account identifier for live warehouse queries |
| `SNOWFLAKE_PAT` | `replace-with-readonly-pat` | Yes | Programmatic access token for read-only warehouse queries |
| `SNOWFLAKE_WAREHOUSE` | `ANALYTICS_READONLY_WH` | Yes | Read-only compute warehouse name |
| `SNOWFLAKE_ROLE` | `ANALYST_READONLY_ROLE` | Yes | Read-only database role |
| `TOWER_CASE_DB` | `./data/request-cases.db` | Yes | Path to the append-only SQLite custody case database |
| `TOWER_PAGE_H` | `6` | Yes | Hours after collection at which a watch case escalates to `1102 Missing` |
| `TOWER_CENTRE_GRACE_MIN` | `60` | Yes | Minutes after a sister item arrives before an un-scanned sibling is flagged left-behind |
| `TOWER_ACCESSION_MIN` | `30` | Yes | Minutes allowed between front-desk drop scan and lab/warehouse accession |

## 3. Extension Recipe

1. Copy `.env.example` to `.env` and configure `TOWER_PAGE_H`, `TOWER_CENTRE_GRACE_MIN`, and `TOWER_ACCESSION_MIN` for your network's SLA.
2. Adapt the table names in `src/lab/line_events.py` and `src/tracer/missing_tubes.py` to your Snowflake, BigQuery, or PostgreSQL event tables.
3. Schedule `case_store.py sync` every 15 minutes via systemd timer or cron and wire `1102 Missing` transitions to Slack/PagerDuty.

## 4. Operations Runbook

### 1. Run zero-credential SPC + custody demo

```bash
python3 bin/tower-demo.py
```

### 2. Run unit test suite

```bash
PYTHONPATH=src/lab:src/tracer pytest -q src/
```

### 3. List open custody cases

```bash
python3 src/tracer/case_store.py list
```
