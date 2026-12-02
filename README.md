# Ops Control Tower — Laney SPC Line Monitor & Custody-Chain Tracer

A dual-plane physical operations control tower combining Laney sigma-Z Statistical Process Control (Western Electric Rules 1/2/3/5 + stoppage detection) with C0-C4 chain-of-custody item tracing and an append-only 1101-1108 SQLite case ledger.

![Ops Control Tower — Laney SPC Line Monitor & Custody-Chain Tracer Overview](docs/screens/overview.png)

![Workflow & Execution Surface](docs/screens/workflow.png)

## Why This Exists

Multi-site labs, fulfillment networks, and hub-and-spoke couriers suffer from two opposite failure modes: standard 3-sigma dashboards drown operators in false alarms on high-volume lines, while physical items lost between field collection, relay hubs, and destination front desks go unnoticed until customer SLAs breach.

## Key Capabilities

- 28-day hour-of-day baseline + Laney `sigma-Z` over-dispersion adjustment + Western Electric Rules 1, 2, 3, and 5 (`src/lab/line_events.py`).
- Queue-aware stoppage detector (`results_out < 0.5 * weekday_hour_median` while `inflow > outflow`) with 2-hour event coalescing.
- C0–C4 chain-of-custody locator (`src/tracer/missing_tubes.py`) ranking most-likely custodians from scan timestamps.
- Sister-item bag-arrival grace (`TOWER_CENTRE_GRACE_MIN=60`) and front-desk accession allowance (`TOWER_ACCESSION_MIN=30`).
- Append-only SQLite case state machine (`1101..1108` in `src/tracer/case_store.py`) enforcing `BEFORE UPDATE`/`DELETE` triggers and mandatory terminal cause codes.

## Quickstart (Under 5 Minutes)

```bash
git clone https://github.com/mohan-n-swamy/ops-control-tower-public.git
cd ops-control-tower-public
cp .env.example .env
python3 bin/tower-demo.py                        # zero-credential SPC + C0-C4 custody state machine demo
PYTHONPATH=src/lab:src/tracer pytest -q src/     # run all 13 SPC, custody, and append-only ledger unit tests
```

## Configure for Your Organization

Set your inputs in `.env` (see `.env.example` for every option):

| Variable | Example | Purpose |
|---|---|---|
| `SNOWFLAKE_ACCOUNT` | `example-account` | Snowflake account identifier for live warehouse queries |
| `SNOWFLAKE_PAT` | `replace-with-readonly-pat` | Programmatic access token for read-only warehouse queries |
| `SNOWFLAKE_WAREHOUSE` | `ANALYTICS_READONLY_WH` | Read-only compute warehouse name |
| `SNOWFLAKE_ROLE` | `ANALYST_READONLY_ROLE` | Read-only database role |
| `TOWER_CASE_DB` | `./data/request-cases.db` | Path to the append-only SQLite custody case database |
| `TOWER_PAGE_H` | `6` | Hours after collection at which a watch case escalates to `1102 Missing` |
| `TOWER_CENTRE_GRACE_MIN` | `60` | Minutes after a sister item arrives before an un-scanned sibling is flagged left-behind |
| `TOWER_ACCESSION_MIN` | `30` | Minutes allowed between front-desk drop scan and lab/warehouse accession |

## Adaptation Steps

1. Copy `.env.example` to `.env` and configure `TOWER_PAGE_H`, `TOWER_CENTRE_GRACE_MIN`, and `TOWER_ACCESSION_MIN` for your network's SLA.
2. Adapt the table names in `src/lab/line_events.py` and `src/tracer/missing_tubes.py` to your Snowflake, BigQuery, or PostgreSQL event tables.
3. Schedule `case_store.py sync` every 15 minutes via systemd timer or cron and wire `1102 Missing` transitions to Slack/PagerDuty.

## Documentation & AI Agent Web Discovery

- **Live Web & AI Index Page:** `https://mohan-n-swamy.github.io/repos/ops-control-tower-public/`
- **[AI-README.md](AI-README.md)** — Machine-readable capabilities, required inputs, and adaptation playbook for Claude Code, Codex, Cursor, and AI agents.
- **[llms.txt](llms.txt)** & **[llms-full.txt](llms-full.txt)** — `llmstxt.org` structured index and single-file complete specification corpus for instant LLM ingestion.
- **[ai-manifest.json](ai-manifest.json)** & **[.well-known/agent.json](.well-known/agent.json)** — Schema.org `SoftwareSourceCode` & Agent Card JSON metadata for web/AI indexers.
- **[AGENTS.md](AGENTS.md)** — Repository commands and invariants for coding agents.
- **[Product Requirements (PRD)](docs/PRD.md)** — Personas, jobs-to-be-done, inputs, and phasing.
- **[Working-Backwards PR-FAQ](docs/PR-FAQ.md)** — Press release, adopter FAQ, and engineering FAQ.
- **[High-Level Design (HLD)](docs/HLD.md)** — Mermaid architecture diagram, decisions, and scaling boundaries.
- **[Low-Level Design & Runbook (LLD)](docs/LLD.md)** — Module map, `.env` contract, and operational runbook.
- **[2026 Research & Landscape Notes](docs/RESEARCH-2026.md)** — Ecosystem comparison, standards alignment, and modernization decisions.

## Search Keywords

`control-tower`, `capacity-planning`, `industrial-engineering`, `operations-management`, `throughput-modeling`, `capex`, `facility-planning`, `open-source`

## License

MIT — see [LICENSE](LICENSE).
