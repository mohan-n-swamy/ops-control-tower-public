"""Missing-sample cases, one per request (Spec 2026-09-25). Append-only events; state = latest event (E5).

States (pre-PRD, problem 1):
  1101 Watch (amber, no page) · 1102 Missing · 1103 Acknowledged · 1104 Searching · 1105 Recovered
  1106 Recollection booked · 1107 Declared lost · 1108 Closed
1107 needs the report cut-off, an open decision; it is set by hand for now.

The machine opens 1101 at the watch deadline, escalates page-lane cases to 1102 at PAGE_H, moves to 1105 on a RAW receipt and to 1106 on a rebooked task.
People move 1103, 1104, 1107 and 1108.

Usage:
  python case_store.py sync                      # run the tracer, apply transitions
  python case_store.py list                      # open cases
  python case_store.py move <request_id> <state> --by <name> [--note <text>]
DB: $TOWER_CASE_DB (default ../../.private-data/request-cases.db; the per-tube cases.db of 25 Sep is kept
as history). Holds names and phones, keep it private.
"""
import argparse, json, os, sqlite3, sys
from datetime import datetime, timezone
from pathlib import Path

NAMES = {1101: "Watch", 1102: "Missing", 1103: "Acknowledged", 1104: "Searching", 1105: "Recovered",
         1106: "Recollection booked", 1107: "Declared lost", 1108: "Closed"}
OPEN = {1101, 1102, 1103, 1104}
# watch opens at the tracer deadline (4 h); the page lane escalates to Missing at PAGE_H = 6 h, because
# a tube still out at 6 h has already broken TAT and needs action whether it is late or lost (Spec 2026-09-25).
# Centre lane (sisters arrived, this vial did not) is Missing at the 4 h watch itself; first question to the
# centre is "was it drawn?".
PAGE_H = float(os.environ.get("TOWER_PAGE_H", 6))
# sisters reached the lab this long ago and this vial did not: it travelled separately (left behind).
# Under this grace window, many late-appearing items are simply the destination desk still scanning the same bag.
CENTRE_GRACE_MIN = float(os.environ.get("TOWER_CENTRE_GRACE_MIN", 60))
# dropped at the lab front desk and not accessioned within ACCESSION_TAT (0.5 h in the logistics master for every
# row, 30 d to 25 Sep): the tube is inside the lab. Without a drop scan the collection clock applies (fallback).
ACCESSION_MIN = float(os.environ.get("TOWER_ACCESSION_MIN", 30))
# who may move a case where; the machine only ever opens, recovers or marks recollection
# open -> 1108 is the false-alarm close (test order, wrong data); the cause note is mandatory
ALLOWED = {1101: {1102, 1105, 1106, 1108}, 1102: {1103, 1105, 1106, 1108}, 1103: {1104, 1105, 1106, 1107, 1108}, 1104: {1105, 1106, 1107, 1108},
           1105: {1108}, 1106: {1105, 1108}, 1107: {1105, 1108},
           1108: {1108}}  # 1108 -> 1108: an appended correction (e.g. adding a cause), never an edit
NEEDS_CAUSE = {1107, 1108}  # declared lost and closed need a cause from CAUSES: these are the labels we learn from
CAUSES = ("not_drawn",     # customer did not give it; the tube was scanned and ticked anyway
          "left_behind",   # drawn, left at the centre, in the kit or at the hub; found
          "sent_later",    # drawn, travelled on a later trip; arrived
          "lost",          # drawn, never found
          "data_error",    # test order, wrong request, relabel, scanner or sync error
          "damaged",       # drawn, leaked or broken in transit (packet skipped)
          "valid_reason")  # a reason existed off-system (cancelled, collect later, rejected) and was not recorded

DB = Path(os.environ.get("TOWER_CASE_DB", Path(__file__).resolve().parents[2] / ".private-data" / "request-cases.db"))


def connect(path=DB):
    db = sqlite3.connect(path)
    db.executescript("""
      CREATE TABLE IF NOT EXISTS case_event (
        id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, state INTEGER NOT NULL,
        at TEXT NOT NULL, actor TEXT NOT NULL, detail TEXT);
      CREATE INDEX IF NOT EXISTS case_event_case ON case_event(case_id, id);
      CREATE TRIGGER IF NOT EXISTS case_event_no_update BEFORE UPDATE ON case_event
        BEGIN SELECT RAISE(ABORT, 'case_event is append-only'); END;
      CREATE TRIGGER IF NOT EXISTS case_event_no_delete BEFORE DELETE ON case_event
        BEGIN SELECT RAISE(ABORT, 'case_event is append-only'); END;
      DROP VIEW IF EXISTS case_now;
      CREATE VIEW case_now AS
        SELECT e.case_id, e.state, e.at, e.actor,
               (SELECT detail FROM case_event o WHERE o.case_id = e.case_id
                  AND json_extract(o.detail, '$.request_id') IS NOT NULL ORDER BY id DESC LIMIT 1) opened
        FROM case_event e WHERE e.id = (SELECT MAX(id) FROM case_event i WHERE i.case_id = e.case_id
                                         AND i.actor <> 'tracer:facts');""")
    return db


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def state(db, case_id):
    r = db.execute("SELECT state FROM case_now WHERE case_id = ?", (case_id,)).fetchone()
    return r and r[0]


def move(db, case_id, to, actor, detail=None):
    cur = state(db, case_id)
    if cur is None and to not in (1101, 1102):
        raise ValueError(f"{case_id}: no case")
    if cur is not None and to not in ALLOWED[cur]:
        raise ValueError(f"{case_id}: {cur} {NAMES[cur]} -> {to} not allowed")
    if to in NEEDS_CAUSE and (detail or {}).get("cause") not in CAUSES:
        raise ValueError(f"{case_id}: {NAMES[to]} needs --cause, one of {', '.join(CAUSES)}")
    db.execute("INSERT INTO case_event(case_id, state, at, actor, detail) VALUES (?,?,?,?,?)",
               (case_id, to, now(), actor, json.dumps(detail) if detail else None))


# facts worth a new event when they change; overdue hours change every run and are left out
FACTS = ("lane", "ask_first", "hub", "collector_id", "runner_id", "tubes")
LOOKBACK_H = 168  # the tracer's window; a case older than this drops out of the tracer without being resolved


def group(found):
    """Tracer rows (one per tube) -> one case per request. Lane, hub and people are request-level already."""
    cases = {}
    for f in found:
        c = cases.setdefault(f["request_id"], {k: f.get(k) for k in (
            "request_id", "city", "lane", "ask_first", "hub", "collector_id", "runner_id", "slot_ist",
            "collected_ist", "recollection_booked_ist", "sister_gap_min", "logistic_tat_h", "fatal_tat_h",
            "tat_from_master")} | {"age_h": 0, "tubes": []})
        c["age_h"] = max(c["age_h"], f.get("age_h", 0))
        if f.get("lab_drop_min") is not None:
            c["lab_drop_min"] = max(c.get("lab_drop_min") or 0, f["lab_drop_min"])
        c["tubes"].append({k: f.get(k) for k in ("sample_id", "vial", "stage", "barcode", "barcode_scanned_ist",
                                                  "barcode_photo", "lab_not_received")})
    for c in cases.values():
        c["tubes"].sort(key=lambda t: str(t["sample_id"]))
    return cases


def facts(db, case_id):
    """Latest facts snapshot: the newest event carrying a request_id."""
    for (d,) in db.execute("SELECT detail FROM case_event WHERE case_id = ? ORDER BY id DESC", (case_id,)):
        d = json.loads(d or "{}")
        if "request_id" in d:
            return d
    return {}


def sync(db, found, received_at):
    """found: tracer rows (one per missing tube). received_at(sample_ids) -> {sample_id: iso time} of RAW receipts."""
    log = []
    seen = group(found)
    for sid, f in seen.items():
        cur = state(db, sid)
        if cur is None:
            move(db, sid, 1101, "tracer", f); log.append((sid, 1101))
            cur = 1101
        elif cur in OPEN and any(f.get(k) != facts(db, sid).get(k) for k in FACTS):
            # same state, new facts: append, never edit (log entry not counted as a transition)
            db.execute("INSERT INTO case_event(case_id, state, at, actor, detail) VALUES (?,?,?,?,?)",
                       (sid, cur, now(), "tracer:facts", json.dumps(f)))
        # sisters arrived, this vial did not: the bag reached the lab without it -> Missing at once (Mohan).
        # nothing arrived yet: still in flow -> Missing only at PAGE_H, when TAT is already broken.
        centre_missing = f.get("lane") == "centre" and (f.get("sister_gap_min") or 0) >= CENTRE_GRACE_MIN
        # nothing at the lab: Missing at the order's fatal TAT from the logistics master (PAGE_H only if absent)
        fatal = f.get("fatal_tat_h") or PAGE_H
        desk_missing = (f.get("lab_drop_min") or 0) >= ACCESSION_MIN
        if cur == 1101 and (centre_missing or desk_missing or f.get("age_h", 0) >= fatal):
            move(db, sid, 1102, "tracer", {"missing_at_age_h": f["age_h"], "lane": f.get("lane")}); log.append((sid, 1102))
            cur = 1102
        if f.get("recollection_booked_ist") and cur in OPEN:
            move(db, sid, 1106, "tracer", {"recollection_booked_ist": f["recollection_booked_ist"]})
            log.append((sid, 1106))
    waiting = [r[0] for r in db.execute("SELECT case_id FROM case_now WHERE state IN (1101,1102,1103,1104,1106,1107)")]
    tubes = {cid: [str(t["sample_id"]) for t in facts(db, cid).get("tubes", [])] for cid in waiting}
    got = received_at([t for ts_ in tubes.values() for t in ts_])
    for cid in waiting:
        if tubes[cid] and all(t in got for t in tubes[cid]):
            move(db, cid, 1105, "tracer", {"received_at": {t: got[t] for t in tubes[cid]}}); log.append((cid, 1105))
        elif cid not in seen and facts(db, cid).get("age_h", LOOKBACK_H) < LOOKBACK_H - 1:
            # ponytail: the tracer no longer lists it, so every tube was received, covered or cancelled;
            # a per-tube reason needs one more query per case, add if closure causes need it
            move(db, cid, 1105, "tracer", {"resolved": "no longer missing: received, covered or cancelled"})
            log.append((cid, 1105))
    db.commit()
    return log


def bags(db):
    """Page-lane cases (nothing at the lab) grouped by FieldCollector, hub and collection day: one bag, one call.
    ponytail: day is the trip proxy; split by hub-drop run if one FieldCollector ever carries two bags a day."""
    out = {}
    for cid, st in db.execute("SELECT case_id, state FROM case_now WHERE state IN (1101,1102,1103,1104)"):
        f = facts(db, cid)
        if f.get("lane") != "page":
            continue
        key = (f.get("collector_id"), f.get("hub"), (f.get("collected_ist") or "")[:6])
        b = out.setdefault(key, {"collector_id": key[0], "hub": key[1], "day": key[2], "collector_name": None, "cases": []})
        b["cases"].append(f | {"state": st})
    for b in out.values():
        b["cases"].sort(key=lambda x: x.get("collected_ist") or "")
    return sorted(out.values(), key=lambda b: (-max(x["state"] for x in b["cases"]), -len(b["cases"])))


def learn(db):
    """Cause by pattern over resolved cases: which lane / vial / mode ends how. Rules follow these counts."""
    from collections import Counter
    rows = Counter()
    for cid, st, detail in db.execute("SELECT case_id, state, (SELECT detail FROM case_event e WHERE e.case_id = n.case_id "
                                      "AND e.state = n.state ORDER BY id DESC LIMIT 1) FROM case_now n WHERE state IN (1105, 1108)"):
        d, f = json.loads(detail or "{}"), facts(db, cid)
        cause = "arrived" if st == 1105 else d.get("cause", "unlabelled")
        for t in f.get("tubes", []):
            v = t["vial"].lower()
            vg = "urine/stool" if ("urine" in v or "stool" in v) else "fluoride" if v.startswith("fluoride") else "blood/other"
            rows[(f.get("lane"), "CollectionSite" if t.get("stage") == "C0" else "At-Home", vg, cause)] += 1
    print("lane | mode | vial group | cause | vials")
    for k, n in sorted(rows.items()):
        print(" | ".join(map(str, k)), "|", n)


def raw_receipts(ids):
    from missing_tubes import q
    ids = [i for i in ids if str(i).isdigit()]
    if not ids:
        return {}
    rows = q(f"""SELECT SAMPLE_ID sid, MIN(RECEIVED_AT) r FROM ops_warehouse.raw_sample_metadata
                 WHERE SAMPLE_ID IN ({','.join(ids)}) GROUP BY 1 HAVING MIN(RECEIVED_AT) IS NOT NULL""")
    return {r["sid"]: datetime.fromtimestamp(float(r["r"]), timezone.utc).isoformat(timespec="seconds") for r in rows}


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("sync")
    sub.add_parser("list")
    sub.add_parser("learn")
    sub.add_parser("bags")
    m = sub.add_parser("move")
    m.add_argument("case_id"); m.add_argument("state", type=int, choices=sorted(NAMES))
    m.add_argument("--by", required=True); m.add_argument("--note"); m.add_argument("--cause", choices=CAUSES)
    a = ap.parse_args()
    db = connect()
    if a.cmd == "sync":
        from missing_tubes import find
        for sid, st in sync(db, find(), raw_receipts):
            print(f"{now()} {sid} -> {st} {NAMES[st]}")
    elif a.cmd == "move":
        try:
            move(db, a.case_id, a.state, a.by, {"cause": a.cause, "note": a.note}); db.commit()
        except ValueError as e:
            sys.exit(str(e))
    elif a.cmd == "learn":
        learn(db)
    elif a.cmd == "bags":
        for b in bags(db):
            print(f"{b['collector_id']} {b['collector_name'] or ''} | {b['hub']} | {b['day']} | {len(b['cases'])} request(s): "
                  + "; ".join(f"{x['request_id']} {len(x['tubes'])} tube(s) {x['collected_ist']} [{NAMES[x['state']]}]" for x in b["cases"]))
    else:
        for cid, st, at, actor, opened in db.execute(
                "SELECT * FROM case_now WHERE state NOT IN (1105, 1108) ORDER BY state DESC, json_extract(opened,'$.collected_ist')"):
            o = json.loads(opened)
            vials = ", ".join(f"{t['vial'][:10]} {t.get('barcode') or 'NO-BARCODE'}" for t in o["tubes"])
            print(f"{cid} | {len(o['tubes'])} tube(s): {vials} | collected {o['collected_ist']} | {o['hub']} | "
                  f"collector {o['collector_id']} runner {o['runner_id'] or '-'} | {o['lane']} {o.get('ask_first') or ''} | "
                  f"{st} {NAMES[st]} since {at}")

if __name__ == "__main__":
    main()
