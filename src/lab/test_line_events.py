from datetime import datetime, timedelta
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from line_events import events


def test_laney_spc_detects_slowdown_and_stoppage():
    start_dt = datetime(2026, 10, 1, 0, 0)
    base_start = start_dt - timedelta(days=28)
    out_rows = []
    in_rows = []

    # 28 days of stable baseline at hour 10: mean=45m, sd=6m, n=30
    for d in range(28):
        h_str = (base_start + timedelta(days=d)).replace(hour=10).strftime("%Y-%m-%d %H")
        out_rows.append({"lab": "SITE-1", "dep": "CORE", "h": h_str, "n": 30, "mean": 45.0 + (d % 3 - 1) * 0.8, "sd": 6.0})
        in_rows.append({"lab": "SITE-1", "dep": "CORE", "h": h_str, "n_in": 30})

    # Post-cutover: severe slowdown at 2026-10-01 10:00 (mean=95m >> 45m + 3*sigma/sqrt(n))
    h_slow = "2026-10-01 10"
    out_rows.append({"lab": "SITE-1", "dep": "CORE", "h": h_slow, "n": 25, "mean": 95.0, "sd": 8.0})
    in_rows.append({"lab": "SITE-1", "dep": "CORE", "h": h_slow, "n_in": 25})

    # Post-cutover: stoppage at 2026-10-02 10:00 (results out=2 < 0.5*30 while n_in=32 > 2)
    h_stop = "2026-10-02 10"
    out_rows.append({"lab": "SITE-1", "dep": "CORE", "h": h_stop, "n": 2, "mean": 50.0, "sd": 5.0})
    in_rows.append({"lab": "SITE-1", "dep": "CORE", "h": h_stop, "n_in": 32})

    diag = {}
    found = events(out_rows, in_rows, "2026-10-01", laney=True, diag=diag)
    kinds = {e["kind"] for e in found}
    assert "slower" in kinds, f"Expected slower signal in {found}"
    assert "stopped" in kinds, f"Expected stopped signal in {found}"
    assert ("SITE-1", "CORE") in diag
