"""Backtest of the missing-tube rule with lanes (agreed 2026-09-25).

For every At-Home / CollectionSite tube collected in the window: which rule removes it, and if none does
and it has no RAW receipt by collection + DEADLINE_H, which lane its alarm goes to.
Lane is judged as of the alarm time: did any tube on the request reach the lab by then?
Outcome: received later (a late alarm) or never received.
Removal rules use today's status, so a tube marked after the alarm counts as removed: a small leak.

Usage: python backtest_lanes.py [--start 2026-08-01] [--end 2026-09-21] [--deadline-h 6]
"""
import argparse
from datetime import date

from missing_tubes import q

SQL = """
WITH tube AS (
  SELECT s.ID sid, s.OMS_REQUEST_ID rid, s.OMS_ORDER_ID aoid, s.STATUS st, v.VIAL_TYPE vt, od.ct,
         s.CREATED_AT sc, x.COLLECTED_AT c, NULLIF(TRIM(x.COLLECT_LATER_REASON),'') clr,
         NULLIF(TRIM(x.NOT_RECEIVED_REASON),'') nrr
  FROM ops_warehouse.samples s
  JOIN ops_warehouse.sample_metadata x ON x.SAMPLE_ID = s.ID AND x.DELETED_AT IS NULL
  JOIN ops_warehouse.master_container_types v ON v.ID = s.VIAL_TYPE_ID AND v.DELETED_AT IS NULL
       AND NULLIF(TRIM(v.CONTAINER_NAME),'') IS NOT NULL
  JOIN (SELECT OMS_ORDER_ID, ANY_VALUE(COLLECTION_TYPE) ct FROM ops_warehouse.order_details GROUP BY 1) od
       ON od.OMS_ORDER_ID = s.OMS_ORDER_ID AND od.ct IN ('0','4')
  WHERE x.COLLECTED_AT >= '{start}' AND x.COLLECTED_AT < '{end}'
    AND s.STATUS NOT IN ('outsourced','transferred','in_transfer','deleted')),
fr AS (SELECT SAMPLE_ID sid, MIN(RECEIVED_AT) r, MIN(COLLECTED_AT) c0
       FROM ops_warehouse.raw_sample_metadata WHERE SAMPLE_ID IN (SELECT sid FROM tube) GROUP BY 1),
o AS (SELECT t.aoid, MIN(fr.r) first_r FROM tube t JOIN fr ON fr.sid = t.sid GROUP BY 1),
late AS (SELECT t.*, COALESCE(fr.c0, t.c) c1, fr.r, o.first_r
  FROM tube t LEFT JOIN fr ON fr.sid = t.sid LEFT JOIN o ON o.aoid = t.aoid
  WHERE fr.r IS NULL OR fr.r > DATEADD('hour', {dh}, COALESCE(fr.c0, t.c))),
cov AS (SELECT m.SAMPLE_ID sid, COUNT(*) tests,
          COUNT_IF(EXISTS (SELECT 1 FROM ops_warehouse.test_sample_mapping m2
                   JOIN ops_warehouse.sample_metadata x2 ON x2.SAMPLE_ID = m2.SAMPLE_ID
                   WHERE m2.OMS_TEST_ID = m.OMS_TEST_ID AND m2.SAMPLE_ID <> m.SAMPLE_ID
                     AND x2.RECEIVED_AT IS NOT NULL)) covered,
          COUNT_IF(TO_VARCHAR(ot.STATUS) IN ('9','10') OR NULLIF(TRIM(ot.CANCELLATION_REASON), '') IS NOT NULL) cancelled
        FROM ops_warehouse.test_sample_mapping m
        LEFT JOIN ops_warehouse.oms_tests ot ON ot.ALNUM_TEST_ID = m.OMS_TEST_ID
        WHERE m.DELETED_AT IS NULL AND m.SAMPLE_ID IN (SELECT sid FROM late) GROUP BY 1),
rq AS (SELECT s.OMS_REQUEST_ID rid, m.RECEIVED_AT r
       FROM ops_warehouse.samples s JOIN ops_warehouse.raw_sample_metadata m ON m.SAMPLE_ID = s.ID
       WHERE s.OMS_REQUEST_ID IN (SELECT rid FROM late) AND m.RECEIVED_AT IS NOT NULL),
tk AS (SELECT t.OMS_REQUEST_ID rid, t.CREATED_AT, e.NAME en, COALESCE(e.IS_TEST, FALSE) et, h.NAME hn
       FROM ops_warehouse.scheduler_tasks t
       LEFT JOIN ops_warehouse.scheduler_COLLECTORS e ON e.ID = t.COLLECTOR_ID
       LEFT JOIN ops_warehouse.scheduler_HUBS h ON h.ID = t.HUB_ID
       WHERE t.OMS_REQUEST_ID IN (SELECT rid FROM late) AND COALESCE(t.IS_DELETED, FALSE) = FALSE
         AND COALESCE(t.IS_CANCELLED, FALSE) = FALSE AND COALESCE(t.STATUS, '') <> 'deleted'),
cls AS (SELECT l.*,
  CASE
    WHEN l.st = 'not_collected_field' THEN '1 FieldCollector marked not collected'
    WHEN COALESCE(cov.tests, 0) > 0 AND cov.cancelled = cov.tests THEN '1 OMS tests cancelled'
    WHEN l.clr IS NOT NULL OR l.vt ILIKE '%2 hour%' THEN '1 collect later / timed'
    WHEN l.nrr IS NOT NULL THEN '1 lab not-received reason'
    WHEN EXISTS (SELECT 1 FROM ops_warehouse.scheduler_containers vv WHERE vv.SAMPLE_ID = l.sid AND vv.STATUS = 'SKIPPED') THEN '1 vial skipped in app'
    WHEN EXISTS (SELECT 1 FROM ops_warehouse.oms_requests r WHERE r.ALNUM_REQUEST_ID = l.rid
           AND NULLIF(TRIM(r.CANCELLATION_REASON), '') IS NOT NULL) THEN '1 request cancelled'
    WHEN EXISTS (SELECT 1 FROM tk WHERE tk.rid = l.rid AND tk.CREATED_AT > l.c1) THEN '1 recollection booked'
    WHEN COALESCE(cov.tests, 0) > 0 AND cov.covered = cov.tests THEN '2 covered by sister'
    WHEN l.first_r IS NOT NULL AND l.sc > l.first_r THEN '2 created at lab'
    WHEN EXISTS (SELECT 1 FROM tk WHERE tk.rid = l.rid AND (tk.et OR tk.en ILIKE ANY ('%test%','%dummy%','%frontdesk%')
                 OR tk.hn ILIKE ANY ('%test%','%sandbox%','%frontdesk%'))) THEN '2 test data'
    WHEN EXISTS (SELECT 1 FROM rq WHERE rq.rid = l.rid AND rq.r > l.c1 AND rq.r <= DATEADD('hour', {dh}, l.c1)) THEN '3 centre'
    ELSE '3 page' END bucket,
  IFF(l.r IS NULL, IFF(l.st = 'not_received', 'never (lab marked not received)', 'never (unmarked)'), 'arrived late') outcome,
  CASE WHEN l.vt ILIKE '%urine%' OR l.vt ILIKE '%stool%' THEN 'urine/stool' WHEN l.vt ILIKE 'fluoride%' THEN 'fluoride' ELSE 'blood/other' END vg
  FROM late l LEFT JOIN cov ON cov.sid = l.sid)
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2026-08-01")
    ap.add_argument("--end", default="2026-09-21")
    ap.add_argument("--deadline-h", type=int, default=6)
    a = ap.parse_args()
    days = (date.fromisoformat(a.end) - date.fromisoformat(a.start)).days
    base = SQL.format(start=a.start, end=a.end, dh=a.deadline_h)
    total = q(base.replace("WITH tube AS", "WITH tube AS", 1) + "SELECT COUNT(*) n FROM tube")[0]["n"]
    print(f"window {a.start} .. {a.end} ({days} days), At-Home + CollectionSite tubes: {total}, deadline {a.deadline_h} h")
    print("\nbucket | outcome | tubes | per day")
    for r in q(base + "SELECT bucket, outcome, COUNT(*) n FROM cls GROUP BY 1,2 ORDER BY 1,2"):
        print(f"{r['bucket']} | {r['outcome']} | {r['n']} | {int(r['n']) / days:.1f}")
    print("\nalarms only (bucket 3): lane | collection | vial group | outcome | tubes | per day")
    for r in q(base + """SELECT bucket, IFF(ct = '4', 'CollectionSite', 'At-Home') mode, vg, outcome, COUNT(*) n FROM cls
                        WHERE bucket LIKE '3%' GROUP BY 1,2,3,4 ORDER BY 1,2,3,4"""):
        print(f"{r['bucket']} | {r['mode']} | {r['vg']} | {r['outcome']} | {r['n']} | {int(r['n']) / days:.2f}")


if __name__ == "__main__":
    main()
