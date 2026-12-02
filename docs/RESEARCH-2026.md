# 2026 Research & Landscape — Physical Network SPC & Custody-Chain Control Towers

## 1. Why Standard SPC Fails on High-Volume Processing Lines

Naive Shewhart X-bar charts compute control limits from within-hour standard deviation (`sigma / sqrt(n)`). When hourly volume `n` is large (50–500 items/hour), `sigma / sqrt(n)` shrinks toward zero and flags normal between-hour batch variation as constant 3-sigma alarms. **Laney's X-bar/sigma-Z adjustment** scales limits by the moving-range dispersion `sigma_Z` of standardized hourly Z-scores, keeping Western Electric Rules 1, 2, 3, and 5 sensitive to genuine equipment slowdowns without alarm fatigue.

## 2. Custody Accounting vs Statistical Monitoring

Physical item losses in hub-and-spoke networks (diagnostic samples, pharmacy totes, parcel bags, sterile surgical kits) are **accounting defects**, not statistical drift. `ops-control-tower-public` separates the two planes:
1. **Statistical Plane (`src/lab/line_events.py`):** Hour-of-day Laney `sigma-Z` slowdown detection + weekday-hour median throughput stoppage detection with 2-hour quiet-window event merging.
2. **Custody Accounting Plane (`src/tracer/missing_tubes.py` & `case_store.py`):** Pinpoints exact last scan (`C0..C4`), suppresses 27% of false alarms when sister items from the same bag arrived `<60` minutes ago, and tracks every open investigation in an append-only SQLite ledger (`1101..1108`) protected by `BEFORE UPDATE` / `BEFORE DELETE` triggers.
