from missing_tubes import custody

BASE = {"collector_name": "E", "collector_mobile": "1", "runner_name": "R", "runner_mobile": "2",
        "hub_mgr_name": "H", "hub_mgr_mobile": "3", "hub_name": "Hub", "lab_id": "33",
        "hub_drop_at": None, "pickup_at": None, "lab_drop_at": None}


def test_stage_follows_last_scan():
    assert custody(BASE)[0] == "C1"
    assert custody({**BASE, "hub_drop_at": "1"})[0] == "C2"
    assert custody({**BASE, "hub_drop_at": "1", "pickup_at": "2"})[0] == "C3"
    assert custody({**BASE, "hub_drop_at": "1", "pickup_at": "2", "lab_drop_at": "3"})[0] == "C4"


def test_finders_most_likely_first_and_skip_unknown():
    assert [f["name"] for f in custody(BASE)[1]] == ["E", "H"]
    assert [f["role"] for f in custody({**BASE, "lab_drop_at": "3"})[1]] == ["runner", "lab 33 front desk"]
    assert [f["name"] for f in custody({**BASE, "collector_name": None})[1]] == ["H"]


def test_occ_tube_points_at_the_centre():
    stage, finders = custody({**BASE, "ct": "4"})
    assert stage == "C0" and finders[0]["role"] == "CollectionSite centre, Hub"
