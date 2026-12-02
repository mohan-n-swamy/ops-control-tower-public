"""Missing-tube tracer. Custody accounting, not SPC.

A tube is MISSING when it was collected (At-Home / CollectionSite) more than DEADLINE_H hours ago,
has no first receipt in RAW (STAGING overwrites RECEIVED_AT), its tests are not all
covered by a received sister tube, and it is neither late-by-design nor lab-created.
Benchmark calibration: a 6 h threshold captures >95% of physical custody losses with low daily alarm noise.

Last custody comes from the scheduler reverse-logistics row for the request's task x vial name:
  none                 -> C1 with the FieldCollector (never dropped at hub)
  COLLECTOR_DROPPED_AT    -> C2 at the hub
  CONNECTOR_PICKUP_AT  -> C3 with the runner
  CONNECTOR_DROP_AT    -> C4 at the lab, not accessioned

Usage: python missing_tubes.py [--lookback-h 48] [--deadline-h 6] [--city HYD]
Env: SNOWFLAKE_ACCOUNT, SNOWFLAKE_PAT (role ANALYST_READONLY_ROLE, warehouse ANALYTICS_READONLY_WH).
"""
import argparse, json, os, sys
from datetime import datetime, timedelta, timezone


IST = timezone(timedelta(hours=5, minutes=30))
# C1 is "no custody scan after collection", not proof the FieldCollector still has it: in the week to
# field operations roughly half of home-collected items carry an explicit hub-drop scan, and site pickups have none.
STAGES = {"C1": "no scan after collection", "C0": "at CollectionSite centre (CollectionSite has no custody scans)", "C2": "at hub, not picked up",
          "C3": "with runner, not dropped at lab", "C4": "dropped at lab, not accessioned"}


def q(sql):
    import httpx
    h = {"Authorization": f"Bearer {os.environ['SNOWFLAKE_PAT']}", "Content-Type": "application/json",
         "Accept": "application/json", "X-Snowflake-Authorization-Token-Type": "PROGRAMMATIC_ACCESS_TOKEN"}
    r = httpx.post(f"https://{os.environ['SNOWFLAKE_ACCOUNT']}.snowflakecomputing.com/api/v2/statements",
                   headers=h, timeout=910, json={"statement": sql, "timeout": 900,
                   "warehouse": os.environ.get("SNOWFLAKE_WAREHOUSE", "ANALYTICS_READONLY_WH"), "role": os.environ.get("SNOWFLAKE_ROLE", "ANALYST_READONLY_ROLE")})
    j = r.json()
    if r.status_code != 200:
        sys.exit(f"snowflake {r.status_code}: {j.get('message', '')[:400]}")
    cols = [c["name"].lower() for c in j["resultSetMetaData"]["rowType"]]
    return [dict(zip(cols, row)) for row in j.get("data", [])]


def sql(lookback_h, deadline_h, city):
    city_f = f"AND s.OMS_CITY_CODE = '{city}'" if city else ""
    return f"""
WITH tube AS (
  SELECT s.ID sid, s.BARCODE bc, NULLIF(TRIM(x.BARCODE_IMAGE_URL),'') img, s.OMS_REQUEST_ID rid, s.OMS_ORDER_ID aoid, s.OMS_CITY_CODE city, v.VIAL_TYPE vt,
         s.CREATED_AT sc, x.COLLECTED_AT c, NULLIF(TRIM(x.COLLECT_LATER_REASON),'') clr, NULLIF(TRIM(x.NOT_RECEIVED_REASON),'') nrr, od.ct, s.STATUS st
  FROM ops_warehouse.samples s
  JOIN ops_warehouse.sample_metadata x ON x.SAMPLE_ID = s.ID
  JOIN ops_warehouse.master_container_types v ON v.ID = s.VIAL_TYPE_ID AND v.DELETED_AT IS NULL
       AND NULLIF(TRIM(v.CONTAINER_NAME),'') IS NOT NULL
  JOIN (SELECT OMS_ORDER_ID, ANY_VALUE(COLLECTION_TYPE) ct FROM ops_warehouse.order_details GROUP BY 1) od
       ON od.OMS_ORDER_ID = s.OMS_ORDER_ID AND od.ct IN ('0','4')
  WHERE x.COLLECTED_AT >= DATEADD('hour', -{lookback_h}, CURRENT_TIMESTAMP())
    AND x.DELETED_AT IS NULL {city_f}
    -- not_received (lab: never arrived) stays IN: it is absent, not explained. Only a recorded
    -- not-collected (not_collected_field) removes a tube.
    AND s.STATUS NOT IN ('outsourced','transferred','in_transfer','deleted','not_collected_field','rejected')
    AND NULLIF(TRIM(s.REJECTION_REASON),'') IS NULL  -- rejected (QNS, leak, wrong vial): recorded, recollection follows
  ),
fr AS (SELECT SAMPLE_ID sid, MIN(RECEIVED_AT) r, MIN(COLLECTED_AT) c0, MIN(BARCODE_SCANNED_AT) scan
       FROM ops_warehouse.raw_sample_metadata WHERE SAMPLE_ID IN (SELECT sid FROM tube) GROUP BY 1),
o AS (SELECT t.aoid, MIN(fr.r) first_r FROM tube t JOIN fr ON fr.sid = t.sid GROUP BY 1),
open AS (SELECT t.*, COALESCE(fr.c0, t.c) c1, fr.scan, o.first_r
  FROM tube t LEFT JOIN fr ON fr.sid = t.sid LEFT JOIN o ON o.aoid = t.aoid
  WHERE fr.r IS NULL
    AND COALESCE(fr.c0, t.c) < DATEADD('hour', -{deadline_h}, CONVERT_TIMEZONE('UTC', CURRENT_TIMESTAMP())::TIMESTAMP_NTZ)
    -- valid reasons recorded against the tube (Spec 2026-09-25): collect later, lab not-received reason,
    -- vial skipped in the scheduler app; timed urine is late by design
    AND t.clr IS NULL AND t.nrr IS NULL AND t.vt NOT ILIKE '%2 hour%'
    AND NOT EXISTS (SELECT 1 FROM ops_warehouse.scheduler_containers vv WHERE vv.SAMPLE_ID = t.sid AND vv.STATUS = 'SKIPPED')
    AND NOT EXISTS (SELECT 1 FROM ops_warehouse.oms_requests r WHERE r.ALNUM_REQUEST_ID = t.rid
           AND NULLIF(TRIM(r.CANCELLATION_REASON), '') IS NOT NULL)
    AND NOT (o.first_r IS NOT NULL AND t.sc > o.first_r)),
cov AS (SELECT m.SAMPLE_ID sid, COUNT(*) tests,
          COUNT_IF(EXISTS (SELECT 1 FROM ops_warehouse.test_sample_mapping m2
                   JOIN ops_warehouse.sample_metadata x2 ON x2.SAMPLE_ID = m2.SAMPLE_ID
                   WHERE m2.OMS_TEST_ID = m.OMS_TEST_ID AND m2.SAMPLE_ID <> m.SAMPLE_ID
                     AND x2.RECEIVED_AT IS NOT NULL)) covered,
          -- OMS test cancelled: the reason is usually filled while status stays 1, so either counts
          COUNT_IF(TO_VARCHAR(ot.STATUS) IN ('9','10') OR NULLIF(TRIM(ot.CANCELLATION_REASON), '') IS NOT NULL) cancelled
        FROM ops_warehouse.test_sample_mapping m
        LEFT JOIN ops_warehouse.oms_tests ot ON ot.ALNUM_TEST_ID = m.OMS_TEST_ID
        WHERE m.DELETED_AT IS NULL AND m.SAMPLE_ID IN (SELECT sid FROM open) GROUP BY 1),
-- OMS's own task record: has the collector even when the scheduler has no task (CollectionSite) or only a
-- 'reserved' one with no FieldCollector. RAW, latest version per task, done (3); nearest completion to collection wins.
om AS (SELECT op.sid, t.COLLECTOR_ID eid, t.COLLECTOR_NAME ename, t.COLLECTOR_MOBILE emob, t.HUB_NAME hub
       FROM open op
       JOIN ops_warehouse.raw_oms_requests r ON r.ALNUM_REQUEST_ID = op.rid
       JOIN (SELECT * FROM ops_warehouse.raw_oms_tasks QUALIFY ROW_NUMBER() OVER (PARTITION BY ID ORDER BY UPDATED_ON DESC) = 1) t
         ON t.REQUEST_ID = r.ID AND TO_VARCHAR(t.TASK_STATUS) = '3'
       QUALIFY ROW_NUMBER() OVER (PARTITION BY op.sid ORDER BY
         ABS(DATEDIFF('minute', TRY_TO_TIMESTAMP_NTZ(TO_VARCHAR(t.TASK_COMPLETED_DATE_TIME)), op.c1)) NULLS LAST) = 1),
-- allowance from the logistics master (GOLD ops_warehouse, per request): watch at LOGISTIC_TAT,
-- missing at FATAL_TAT. Fallback when the master has no row yet: At-Home 3/4 h, CollectionSite 4/5 h (mode, 30 d to 25 Sep).
tat AS (SELECT ALNUM_REQUEST_ID rid, MAX(LOGISTIC_TAT) ltat, MAX(FATAL_TAT) ftat
        FROM ops_warehouse.logistics_sla_master WHERE ALNUM_REQUEST_ID IN (SELECT rid FROM open) GROUP BY 1),
-- did a sister reach the lab AFTER this vial was collected? Only that proves "the bag came without it":
-- a later draw (PPBS, GTT: ~2 h after the rest) has sisters that arrived before it even existed.
rq AS (SELECT op.sid, MIN(m.RECEIVED_AT) req_first_r
       FROM open op JOIN ops_warehouse.samples s ON s.OMS_REQUEST_ID = op.rid AND s.ID <> op.sid
       JOIN ops_warehouse.raw_sample_metadata m ON m.SAMPLE_ID = s.ID AND m.RECEIVED_AT > op.c1
       GROUP BY 1)
SELECT op.sid, op.st, rq.req_first_r,
       COALESCE(tat.ltat, IFF(op.ct = '4', 4.0, 3.0)) ltat, COALESCE(tat.ftat, IFF(op.ct = '4', 5.0, 4.0)) ftat, tat.rid IS NOT NULL tat_from_master, op.bc, op.scan, op.img, op.rid, op.city, op.vt, op.ct, op.c1 collected_at,
       -- only the slot time: SLOT_DATA also carries patient name, phone and address
       TRY_TO_TIMESTAMP_NTZ(PARSE_JSON(tk.SLOT_DATA):request_detail:slot_start_datetime::STRING) slot_at,
       (SELECT MIN(t2.CREATED_AT) FROM ops_warehouse.scheduler_tasks t2
         WHERE t2.OMS_REQUEST_ID = op.rid AND t2.CREATED_AT > op.c1 AND COALESCE(t2.IS_DELETED, FALSE) = FALSE
           AND COALESCE(t2.IS_CANCELLED, FALSE) = FALSE AND COALESCE(t2.STATUS, '') <> 'deleted') recollect_task_at, op.first_r sister_received_at,
       COALESCE(cov.tests, 0) tests,
       COALESCE(rl.COLLECTOR_ID, tk.COLLECTOR_ID, om.eid) collector_id, rl.CONNECTOR_ID connector_id, tk.HUB_ID hub_id,
       rl.COLLECTOR_DROPPED_AT hub_drop_at, rl.CONNECTOR_PICKUP_AT pickup_at, rl.CONNECTOR_DROP_AT lab_drop_at,
       COALESCE(em.NAME, om.ename) collector_name, COALESCE(em.MOBILE_NUMBER, om.emob) collector_mobile, cn.NAME runner_name, cn.MOBILE_NUMBER runner_mobile,
       COALESCE(hb.NAME, om.hub) hub_name, hb.SERVICING_LAB_ID lab_id, hm.NAME hub_mgr_name, hm.MOBILE_NUMBER hub_mgr_mobile
FROM open op
LEFT JOIN cov ON cov.sid = op.sid
LEFT JOIN rq ON rq.sid = op.sid
LEFT JOIN tat ON tat.rid = op.rid
LEFT JOIN om ON om.sid = op.sid
LEFT JOIN ops_warehouse.scheduler_tasks tk ON tk.OMS_REQUEST_ID = op.rid AND tk.IS_DELETED = FALSE
       AND COALESCE(tk.IS_CANCELLED, FALSE) = FALSE AND COALESCE(tk.STATUS, '') <> 'deleted'
-- REVERSE_LOGISTICS.ORDER_ID is not the OMS order number and DROP_OFF_AT_HUB_ID is not HUBS.ID
-- (both scatter tubes across every city); go through the task, take the hub from the task.
LEFT JOIN ops_warehouse.scheduler_REVERSE_LOGISTICS rl ON rl.TASK_ID = tk.ID AND rl.VIAL_NAME = op.vt
LEFT JOIN ops_warehouse.scheduler_COLLECTORS em ON em.ID = COALESCE(rl.COLLECTOR_ID, tk.COLLECTOR_ID, om.eid)
LEFT JOIN ops_warehouse.scheduler_COLLECTORS cn ON cn.ID = rl.CONNECTOR_ID
LEFT JOIN ops_warehouse.scheduler_HUBS hb ON hb.ID = tk.HUB_ID
LEFT JOIN ops_warehouse.scheduler_COLLECTORS hm ON hm.ID = hb.HMO_collector_ID
WHERE NOT (cov.tests > 0 AND cov.covered = cov.tests)
  AND NOT (cov.tests > 0 AND cov.cancelled = cov.tests)
  -- exclude synthetic test and sandbox records
  AND NOT COALESCE(em.NAME ILIKE ANY ('%test%','%dummy%','%frontdesk%'), FALSE)
  AND NOT COALESCE(hb.NAME ILIKE ANY ('%test%','%sandbox%','%frontdesk%'), FALSE)
  AND NOT COALESCE(em.IS_TEST = TRUE, FALSE)
-- a request can carry several tasks (reschedule, recollection): take the one this tube was collected on
QUALIFY ROW_NUMBER() OVER (PARTITION BY op.sid ORDER BY (tk.COLLECTOR_ID IS NOT NULL) DESC, (tk.CREATED_AT <= op.c1) DESC NULLS LAST, tk.CREATED_AT DESC,
         rl.CONNECTOR_DROP_AT DESC NULLS LAST, rl.CONNECTOR_PICKUP_AT DESC NULLS LAST, rl.COLLECTOR_DROPPED_AT DESC NULLS LAST) = 1
ORDER BY op.c1"""


def ts(v):
    return None if v in (None, "None") else datetime.fromtimestamp(float(v), timezone.utc)


def ist(v):
    t = ts(v)
    return t.astimezone(IST).strftime("%d %b %H:%M") if t else "-"


def person(name, mobile, role):
    return {"role": role, "name": name, "mobile": mobile} if name not in (None, "None") else None


def custody(row):
    """Stage plus who can find the tube, most likely first."""
    collector = person(row["collector_name"], row["collector_mobile"], "FieldCollector")
    runner = person(row["runner_name"], row["runner_mobile"], "runner")
    hub_mgr = person(row["hub_mgr_name"], row["hub_mgr_mobile"], f"hub manager, {row['hub_name']}")
    if ts(row["lab_drop_at"]): stage, finders = "C4", [runner, {"role": f"lab {row['lab_id']} front desk"}]
    elif ts(row["pickup_at"]): stage, finders = "C3", [runner, hub_mgr]
    elif ts(row["hub_drop_at"]): stage, finders = "C2", [hub_mgr, collector]
    elif row.get("ct") == "4": stage, finders = "C0", [{"role": f"CollectionSite centre, {row['hub_name']}"}, collector]
    else: stage, finders = "C1", [collector, hub_mgr]
    return stage, [f for f in finders if f]


def find(lookback_h=168, deadline_h=3, city=None):
    """Open missing tubes right now, one dict per tube."""
    now = datetime.now(timezone.utc)
    cases = []
    for r in q(sql(lookback_h, deadline_h, city and city.upper())):
        stage, finders = custody(r)
        c = ts(r["collected_at"])
        cases.append({"request_id": r["rid"], "sample_id": r["sid"], "city": r["city"], "vial": r["vt"],
                      "slot_ist": ist(r["slot_at"]), "collected_ist": ist(r["collected_at"]),
                      # per-tube label scan: proves the container was labelled, not that it was filled (E19)
                      "barcode": r["bc"] if r["bc"] not in (None, "None", "") else None,
                      "barcode_scanned_ist": ist(r["scan"]) if ts(r["scan"]) else None,
                      "barcode_photo": r["img"] if r["img"] not in (None, "None") else None,
                      "collector_id": r["collector_id"], "runner_id": r["connector_id"],
                      "recollection_booked_ist": ist(r["recollect_task_at"]) if ts(r["recollect_task_at"]) else None,
                      "overdue_h": round((now - c).total_seconds() / 3600 - deadline_h, 1),
                      "age_h": round((now - c).total_seconds() / 3600, 1),
                      # dropped at the lab front desk and not yet received: the clock is the accession allowance
                      "lab_drop_min": round((now - ts(r["lab_drop_at"])).total_seconds() / 60) if ts(r["lab_drop_at"]) else None,
                      "logistic_tat_h": float(r["ltat"]), "fatal_tat_h": float(r["ftat"]),
                      "tat_from_master": r["tat_from_master"] in (True, "true"),
                      "stage": stage, "where": STAGES[stage], "hub": r["hub_name"], "finders": finders,
                      "sister_received": r["sister_received_at"] not in (None, "None"),
                      "tests": int(r["tests"]),
                      # lane: nothing on the request reached the lab -> custody/transit loss, page now;
                      # something did -> this tube most likely never left the centre: daily centre list
                      "lane": "centre" if ts(r["req_first_r"]) else "page",
                      "lab_not_received": r["st"] == "not_received",
                      # minutes since the first sister reached the lab: under ~60 the lab is still scanning the bag
                      "sister_gap_min": round((now - ts(r["req_first_r"])).total_seconds() / 60) if ts(r["req_first_r"]) else None,
                      "ask_first": "was it drawn?" if ts(r["req_first_r"]) else None})
    return [k for k in cases if k["age_h"] >= k["logistic_tat_h"]]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lookback-h", type=int, default=168)
    ap.add_argument("--deadline-h", type=float, default=3)
    ap.add_argument("--city")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    if a.city and not a.city.isalpha():
        sys.exit("--city must be letters only")
    cases = find(a.lookback_h, a.deadline_h, a.city)
    now = datetime.now(timezone.utc)
    if a.json:
        print(json.dumps(cases, indent=1)); return
    print(f"missing tubes as of {now.astimezone(IST):%d %b %H:%M} IST (deadline {a.deadline_h} h): {len(cases)}")
    hdr = ("request", "sample", "vial", "slot IST", "collected IST", "overdue", "stage", "hub", "collector_id", "runner_id", "lane", "ask first", "barcode", "scanned IST", "photo")
    print(" | ".join(hdr))
    for k in cases:
        print(" | ".join(str(x) for x in (k["request_id"], k["sample_id"], k["vial"][:22], k["slot_ist"],
              k["collected_ist"], f"+{k['overdue_h']}h", k["stage"], k["hub"], k["collector_id"], k["runner_id"] or "-",
              k["lane"] + (" (lab: not received)" if k["lab_not_received"] else ""), k["ask_first"] or "", k["barcode"] or "NO BARCODE", k["barcode_scanned_ist"] or "never scanned",
              "photo" if k["barcode_photo"] else "no photo")))
        for f in k["finders"]:
            print(f"    -> {f['role']}: {f.get('name', '')} {f.get('mobile', '')}")

if __name__ == "__main__":
    main()
