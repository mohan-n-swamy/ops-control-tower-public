# AGENTS.md — Ops Control Tower — Laney SPC Line Monitor & Custody-Chain Tracer

Read this file first before modifying `ops-control-tower-public`.

## Purpose

A dual-plane physical operations control tower combining Laney sigma-Z Statistical Process Control (Western Electric Rules 1/2/3/5 + stoppage detection) with C0-C4 chain-of-custody item tracing and an append-only 1101-1108 SQLite case ledger.

## Commands

```bash
python3 bin/tower-demo.py                        # zero-credential SPC + C0-C4 custody state machine demo
PYTHONPATH=src/lab:src/tracer pytest -q src/     # run all 13 SPC, custody, and append-only ledger unit tests
```

## Module Map

  - `src/lab/line_events.py`: 28-day hourly baseline builder, Laney `sigma-Z` calculator, WE Rules 1/2/3/5, and stoppage detector
  - `src/tracer/missing_tubes.py`: Custody SQL template and `custody()` C0–C4 custodian ranker
  - `src/tracer/case_store.py`: Append-only SQLite `1101..1108` state machine, bag grouping, and CLI (`sync`, `list`, `move`)
  - `bin/tower-demo.py`: Zero-credential simulation script exercising both planes end-to-end

## Invariants

1. Keep all organization names, credentials, domains, and thresholds in `.env` or external config files. Never hardcode company names, host IPs, or secrets in source files.
2. Deterministic business logic belongs in code and lookup tables, not inside LLM prompts.
3. Update `docs/HLD.md`, `docs/LLD.md`, and `.env.example` in the same commit whenever an interface or environment variable changes.
4. Run the repository smoke check and secret scan before opening a pull request.
