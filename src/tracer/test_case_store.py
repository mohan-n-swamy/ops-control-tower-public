import sqlite3

import pytest

from case_store import connect, move, state, sync


def tube(sid, rid=None, lane="page", age=5, recollect=None):
    return {"sample_id": sid, "request_id": rid or "R" + sid, "lane": lane, "age_h": age, "vial": "Gel",
            "recollection_booked_ist": recollect}


def test_one_case_per_request_and_idempotent(tmp_path):
    db = connect(tmp_path / "c.db")
    assert sync(db, [tube("1", "R1"), tube("2", "R1")], lambda ids: {}) == [("R1", 1101)]
    assert sync(db, [tube("1", "R1"), tube("2", "R1")], lambda ids: {}) == []


def test_recovers_only_when_every_tube_arrived(tmp_path):
    db = connect(tmp_path / "c.db")
    sync(db, [tube("1", "R1"), tube("2", "R1")], lambda ids: {})
    sync(db, [tube("2", "R1")], lambda ids: {"1": "t"})             # one tube in, one still out
    assert state(db, "R1") in (1101, 1102)
    sync(db, [], lambda ids: {"1": "t", "2": "t"})
    assert state(db, "R1") == 1105


def test_centre_lane_missing_at_once_page_lane_at_6h(tmp_path):
    db = connect(tmp_path / "c.db")
    sync(db, [tube("5", age=5), {**tube("6", lane="centre", age=4.1), "sister_gap_min": 20},
              {**tube("7", lane="centre", age=4.1), "sister_gap_min": 75}], lambda ids: {})
    assert state(db, "R6") == 1101                                 # sisters in 20 min ago: lab still scanning
    assert state(db, "R5") == 1101 and state(db, "R7") == 1102    # sisters in 75 min ago, vial not: missing
    sync(db, [tube("5", age=7)], lambda ids: {})
    assert state(db, "R5") == 1102                                 # nothing in by 6 h: TAT broken


def test_recollection_and_close_needs_cause(tmp_path):
    db = connect(tmp_path / "c.db")
    sync(db, [tube("2", recollect="25 Sep 10:00")], lambda ids: {})
    assert state(db, "R2") == 1106
    with pytest.raises(ValueError):
        move(db, "R2", 1108, "ops")
    with pytest.raises(ValueError):
        move(db, "R2", 1108, "ops", {"cause": "whatever"})           # only the fixed causes
    move(db, "R2", 1108, "ops", {"cause": "not_drawn", "note": "customer gave no urine"})
    assert sync(db, [], lambda ids: {"2": "t"}) == []              # closed stays closed


def test_illegal_move_and_append_only(tmp_path):
    db = connect(tmp_path / "c.db")
    sync(db, [tube("3")], lambda ids: {})
    with pytest.raises(ValueError):
        move(db, "R3", 1104, "ops")
    with pytest.raises(sqlite3.DatabaseError):
        db.execute("DELETE FROM case_event")


def test_new_facts_append_without_changing_state(tmp_path):
    db = connect(tmp_path / "c.db")
    sync(db, [tube("4")], lambda ids: {})
    sync(db, [{**tube("4"), "hub": "H"}], lambda ids: {})
    assert state(db, "R4") == 1101
    assert db.execute("SELECT COUNT(*) FROM case_event").fetchone()[0] == 2


def test_bags_group_page_lane_by_collector_hub_day(tmp_path):
    from case_store import bags
    db = connect(tmp_path / "c.db")
    mk = lambda sid, e, lane="page": {**tube(sid, lane=lane), "collector_id": e, "hub": "CollectionSite K", "collected_ist": "25 Sep 07:04"}
    sync(db, [mk("1", "3133"), mk("2", "3133"), mk("3", "3183"), mk("4", "3133", lane="centre")], lambda ids: {})
    got = {b["collector_id"]: len(b["cases"]) for b in bags(db)}
    assert got == {"3133": 2, "3183": 1}                            # centre-lane request is not in a bag


def test_missing_at_the_orders_own_fatal_tat(tmp_path):
    db = connect(tmp_path / "c.db")
    sync(db, [{**tube("8", age=4.2), "fatal_tat_h": 4.0}, {**tube("9", age=4.2), "fatal_tat_h": 5.0}], lambda ids: {})
    assert state(db, "R8") == 1102 and state(db, "R9") == 1101     # At-Home fatal 4 h vs CollectionSite 5 h


def test_front_desk_drop_uses_accession_allowance(tmp_path):
    db = connect(tmp_path / "c.db")
    sync(db, [{**tube("10", age=3.1), "fatal_tat_h": 4.0, "lab_drop_min": 45},
              {**tube("11", age=3.1), "fatal_tat_h": 4.0, "lab_drop_min": 10}], lambda ids: {})
    assert state(db, "R10") == 1102                                # at the lab 45 min, not accessioned
    assert state(db, "R11") == 1101                                # dropped 10 min ago: still inside allowance
