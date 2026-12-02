#!/usr/bin/env python3
"""Zero-credential demo of Laney sigma-Z SPC line monitoring + C0-C4 custody case state machine."""
from datetime import datetime, timedelta
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "lab"))
sys.path.insert(0, str(ROOT / "src" / "tracer"))

from line_events import events
from case_store import connect, sync, move, state, NAMES
from missing_tubes import custody


def main() -> None:
    start_dt = datetime(2026, 10, 1, 0, 0)
    base_start = start_dt - timedelta(days=28)
    out_rows, in_rows = [], []
    for d in range(28):
        h = (base_start + timedelta(days=d)).replace(hour=9).strftime("%Y-%m-%d %H")
        out_rows.append({"lab": "HUB-NORTH", "dep": "PROCESSING", "h": h, "n": 40, "mean": 38.0 + (d % 2), "sd": 5.0})
        in_rows.append({"lab": "HUB-NORTH", "dep": "PROCESSING", "h": h, "n_in": 40})
    out_rows.append({"lab": "HUB-NORTH", "dep": "PROCESSING", "h": "2026-10-01 09", "n": 36, "mean": 84.0, "sd": 7.0})
    in_rows.append({"lab": "HUB-NORTH", "dep": "PROCESSING", "h": "2026-10-01 09", "n_in": 44})
    spc_events = events(out_rows, in_rows, "2026-10-01", laney=True)

    stage, finders = custody({
        "collector_name": "Jordan", "collector_mobile": "+1-555-0101",
        "runner_name": "Casey", "runner_mobile": "+1-555-0102",
        "hub_mgr_name": "Morgan", "hub_mgr_mobile": "+1-555-0103",
        "hub_name": "Central Relay", "lab_id": "LAB-01",
        "hub_drop_at": "1790842200", "pickup_at": "1790844000", "lab_drop_at": None,
    })

    with tempfile.TemporaryDirectory() as td:
        db = connect(Path(td) / "cases.db")
        transitions = sync(db, [{"sample_id": "ITEM-901", "request_id": "REQ-5001", "lane": "page", "age_h": 6.5, "vial": "Container-A", "recollection_booked_ist": None}], lambda ids: {})
        move(db, "REQ-5001", 1103, "ops.lead", {"note": "Paged courier Casey"})
        cur = state(db, "REQ-5001")

    print(json.dumps({
        "spc_events": spc_events,
        "custody_stage": stage,
        "likely_custodians": finders,
        "case_transitions": transitions,
        "current_case_state": f"{cur} ({NAMES[cur]})",
    }, indent=2, default=str))


if __name__ == "__main__":
    main()
