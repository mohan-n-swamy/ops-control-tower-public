"""Lab line events: every slowdown and stoppage, per lab and department, from a start date.
rigor: small (analysis script; the PRD job's .rigor.md governs the product rules it applies)

Rules (PRD R3 section 7.4, items 8 and 9, and 7.5):
- Line: lab x department (the live proxy; method or analyser line waits on O14).
- Cycle time: sample receipt (first-ever RAW receipt) to first result entered, per test.
- Baseline: the 28 days before --start. Per line and hour of day: centre = mean of hourly means,
  sigma = pooled within-hour standard deviation of individual cycle times.
- Slower: hourly mean cycle time vs centre +- k*sigma/sqrt(n), n = tests in the hour (n >= 10).
  Rules 1 (beyond 3 sigma), 2 (9 in a row above centre), 3 (6 rising), 5 (2 of 3 beyond 2 sigma, upper side).
- Stopped: results out under half the median of the same weekday-hour in the baseline (median >= 10),
  while more tests came in than went out in that hour.
- Events: consecutive signal hours of one kind merge; an event closes after 2 hours without a signal.

Usage: python line_events.py --start 2026-09-22 [--out file.csv]
Env: SNOWFLAKE_ACCOUNT, SNOWFLAKE_PAT (role ANALYST_READONLY_ROLE, warehouse ANALYTICS_READONLY_WH).
"""
import argparse
import csv
import math
import os
import statistics
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone


API = "https://{acct}.snowflakecomputing.com/api/v2/statements"


def q(sql):
    import httpx
    """Run a statement and return all rows as dicts, across every result partition."""
    h = {"Authorization": f"Bearer {os.environ['SNOWFLAKE_PAT']}", "Content-Type": "application/json",
         "Accept": "application/json", "X-Snowflake-Authorization-Token-Type": "PROGRAMMATIC_ACCESS_TOKEN"}
    url = API.format(acct=os.environ["SNOWFLAKE_ACCOUNT"])
    r = httpx.post(url, headers=h, timeout=910, json={"statement": sql, "timeout": 900,
                   "warehouse": os.environ.get("SNOWFLAKE_WAREHOUSE", "ANALYTICS_READONLY_WH"), "role": os.environ.get("SNOWFLAKE_ROLE", "ANALYST_READONLY_ROLE")})
    j = r.json()
    while r.status_code == 202:  # still running
        time.sleep(3)
        r = httpx.get(f"{url}/{j['statementHandle']}", headers=h, timeout=120)
        j = r.json()
    if r.status_code != 200:
        sys.exit(f"snowflake {r.status_code}: {j.get('message', '')[:300]}")
    cols = [c["name"].lower() for c in j["resultSetMetaData"]["rowType"]]
    rows = list(j.get("data", []))
    for p in range(1, len(j["resultSetMetaData"].get("partitionInfo", [{}]))):
        rows += httpx.get(f"{url}/{j['statementHandle']}?partition={p}", headers=h, timeout=120).json().get("data", [])
    return [dict(zip(cols, row)) for row in rows]


def hourly(start, end):
    """Per lab, department and IST hour: tests out with cycle-time mean and sd, and tests in."""
    base = f"""
WITH t AS (SELECT ID, PROCESSING_LAB_ID lab, DEPARTMENT dep, TO_VARCHAR(CENTRAL_OMS_TEST_ID) ct
           FROM ops_warehouse.test_details
           WHERE UPDATED_AT >= '{start}' AND PROCESSING_LAB_ID IS NOT NULL AND DELETED_AT IS NULL),
e AS (SELECT TEST_DETAILS_ID id, MIN(ENTERED_AT) en FROM ops_warehouse.investigation_results
      WHERE ENTERED_AT >= '{start}' AND ENTERED_AT < '{end}' GROUP BY 1),
r AS (SELECT tsm.OMS_TEST_ID ct, MIN(m.RECEIVED_AT) rc
      FROM ops_warehouse.test_sample_mapping tsm JOIN ops_warehouse.raw_sample_metadata m ON m.SAMPLE_ID = tsm.SAMPLE_ID
      WHERE m.RECEIVED_AT >= DATEADD('day', -2, '{start}'::TIMESTAMP_NTZ) GROUP BY 1),
j AS (SELECT t.lab, t.dep, r.rc, e.en, DATEDIFF('minute', r.rc, e.en) cyc
      FROM t JOIN e ON e.id = t.ID JOIN r ON r.ct = t.ct
      WHERE e.en >= r.rc AND DATEDIFF('hour', r.rc, e.en) < 48)"""
    out = q(base + """
SELECT lab, dep, TO_CHAR(DATE_TRUNC('hour', CONVERT_TIMEZONE('UTC','Asia/Kolkata', en)), 'YYYY-MM-DD HH24') h,
       COUNT(*) n, AVG(cyc) mean, STDDEV(cyc) sd FROM j GROUP BY 1,2,3""")
    inn = q(base + """
SELECT lab, dep, TO_CHAR(DATE_TRUNC('hour', CONVERT_TIMEZONE('UTC','Asia/Kolkata', rc)), 'YYYY-MM-DD HH24') h,
       COUNT(*) n_in FROM j GROUP BY 1,2,3""")
    return out, inn


def events(out, inn, start, laney=False, diag=None):
    cut = datetime.strptime(start, "%Y-%m-%d")
    data = defaultdict(dict)  # (lab, dep) -> {hour: {...}}
    for r in out:
        data[(r["lab"], r["dep"])][datetime.strptime(r["h"], "%Y-%m-%d %H")] = {
            "n": int(r["n"]), "mean": float(r["mean"]), "sd": float(r["sd"] or 0), "n_in": 0}
    for r in inn:
        hr = datetime.strptime(r["h"], "%Y-%m-%d %H")
        data[(r["lab"], r["dep"])].setdefault(hr, {"n": 0, "mean": None, "sd": 0, "n_in": 0})["n_in"] = int(r["n_in"])

    log = []
    for (lab, dep), hours in data.items():
        base = {h: v for h, v in hours.items() if h < cut}
        by_hod, by_wh = defaultdict(list), defaultdict(list)
        for h, v in base.items():
            if v["n"] >= 10:
                by_hod[h.hour].append(v)
            by_wh[(h.weekday(), h.hour)].append(v["n"])
        limits = {}
        for hod, vs in by_hod.items():
            if len(vs) < 4:
                continue
            centre = statistics.mean(v["mean"] for v in vs)
            sigma = math.sqrt(statistics.mean(v["sd"] ** 2 for v in vs))
            limits[hod] = (centre, sigma)
        # Laney sigma-Z: spread of standardised hourly means in the baseline; >1 means between-hour noise the
        # within-hour sigma misses (SPC note, section 1). Used to widen the limits when --laney.
        zs = [((v["mean"] - limits[h.hour][0]) / (limits[h.hour][1] / math.sqrt(v["n"])))
              for h, v in sorted(base.items()) if v["n"] >= 10 and h.hour in limits and limits[h.hour][1] > 0]
        mr = [abs(b - a) for a, b in zip(zs, zs[1:])]
        sigma_z = (statistics.mean(mr) / 1.128) if len(mr) >= 20 else 1.0
        if diag is not None:
            diag[(lab, dep)] = round(sigma_z, 1)
        scale = max(sigma_z, 1.0) if laney else 1.0
        span = sorted(h for h in hours if h >= cut)
        if not span:
            continue
        hr, series = span[0], []
        while hr <= span[-1]:
            series.append((hr, hours.get(hr, {"n": 0, "mean": None, "sd": 0, "n_in": 0})))
            hr += timedelta(hours=1)
        # per-hour signals
        sig = []
        z_hist = []
        for i, (h, v) in enumerate(series):
            s = set()
            lim = limits.get(h.hour)
            if lim and v["mean"] is not None and v["n"] >= 10 and lim[1] > 0:
                z = (v["mean"] - lim[0]) / (scale * lim[1] / math.sqrt(v["n"]))
                z_hist.append((i, z))
                if z > 3:
                    s.add("slower:rule1")
                recent = [zz for ii, zz in z_hist if ii > i - 9]
                if len(recent) >= 9 and all(zz > 0 for zz in recent[-9:]):
                    s.add("slower:rule2")
                if len(z_hist) >= 6 and [ii for ii, _ in z_hist[-6:]] == list(range(i - 5, i + 1)):
                    means = [series[ii][1]["mean"] for ii, _ in z_hist[-6:]]
                    if all(b > a for a, b in zip(means, means[1:])):
                        s.add("slower:rule3")
                last3 = [zz for ii, zz in z_hist if ii > i - 3]
                if sum(1 for zz in last3 if zz > 2) >= 2:
                    s.add("slower:rule5")
            med = statistics.median(by_wh[(h.weekday(), h.hour)]) if by_wh.get((h.weekday(), h.hour)) else 0
            if med >= 10 and v["n"] < 0.5 * med and v["n_in"] > v["n"]:
                s.add("stopped")
            sig.append(s)
        # merge into events per kind; close after 2 clear hours
        for kind in ("slower", "stopped"):
            open_ev, clear = None, 0
            for (h, v), s in zip(series, sig):
                hit = any(x.startswith(kind) for x in s)
                if hit:
                    if open_ev is None:
                        open_ev = {"lab": lab, "department": dep, "kind": kind, "start": h, "end": h + timedelta(hours=1),
                                   "rules": set(), "hours": 0, "tests_out": 0, "tests_in": 0, "peak_mean_min": 0,
                                   "centre_min": round(limits[h.hour][0]) if h.hour in limits else None}
                    open_ev["end"] = h + timedelta(hours=1)
                    open_ev["rules"] |= {x for x in s if x.startswith(kind)}
                    open_ev["hours"] += 1
                    clear = 0
                elif open_ev is not None:
                    clear += 1
                if open_ev is not None:
                    open_ev["tests_out"] += v["n"]
                    open_ev["tests_in"] += v["n_in"]
                    if v["mean"] is not None:
                        open_ev["peak_mean_min"] = max(open_ev["peak_mean_min"], round(v["mean"]))
                    if clear >= 2:
                        log.append(open_ev)
                        open_ev, clear = None, 0
            if open_ev is not None:
                log.append(open_ev)
    return sorted(log, key=lambda e: (str(e["lab"]), e["department"], e["start"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True, help="first day to log, YYYY-MM-DD (IST)")
    ap.add_argument("--out", default="lab-line-events.csv")
    ap.add_argument("--laney", action="store_true", help="scale limits by the baseline sigma-Z (overdispersion)")
    a = ap.parse_args()
    s = datetime.strptime(a.start, "%Y-%m-%d")
    base_start = (s - timedelta(days=28)).strftime("%Y-%m-%d")
    end = (datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    out, inn = hourly(base_start, end)
    diag = {}
    log = events(out, inn, a.start, laney=a.laney, diag=diag)
    zs = sorted(diag.values())
    if zs:
        print(f"sigma-Z per line: median {statistics.median(zs)}, min {zs[0]}, max {zs[-1]}, lines {len(zs)}")
    with open(a.out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["lab", "department", "kind", "start_ist", "end_ist", "hours_signalled", "rules",
                    "tests_out", "tests_in", "peak_mean_cycle_min", "centre_cycle_min"])
        for e in log:
            w.writerow([e["lab"], e["department"], e["kind"], e["start"].strftime("%a %d %b %H:00"),
                        e["end"].strftime("%a %d %b %H:00"), e["hours"], " ".join(sorted(e["rules"])),
                        e["tests_out"], e["tests_in"], e["peak_mean_min"], e["centre_min"]])
    print(f"{len(out)} out-hours, {len(inn)} in-hours; {len(log)} events written to {a.out}")


if __name__ == "__main__":
    main()
