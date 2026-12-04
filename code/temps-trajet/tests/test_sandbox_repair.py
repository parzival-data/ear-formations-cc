import pandas as pd

from travel_times.sandbox_repair import repair_cc_result


def _row(code, formation, pivot, cc=1, duration=10.0):
    return {
        "insee_code": code, "name": code, "commune_type": "PC", "cc_count": cc,
        "cluster_id": formation, "formation_id": formation, "formation_source": "PC",
        "slot_index": 1, "medoid_insee": pivot, "medoid_name": pivot, "medoid_type": "PC",
        "duration_to_medoid_min": duration, "assignment_status": "assigned_pc",
    }


def _summary(formations):
    return pd.DataFrame(
        [{"cluster_id": f, "formation_id": f, "formation_source": "PC", "pivot_insee": p,
          "pivot_name": p, "pivot_type": "PC", "slot_index": 1} for f, p in formations]
    )


def _unassigned(code, cc=1):
    return pd.DataFrame([{"insee_code": code, "name": code, "commune_type": "TPC", "cc_count": cc}])


def test_direct_insert_into_closest_formation_with_room():
    assignments = pd.DataFrame([_row("A", "1", "A", duration=0), _row("B", "2", "B", duration=0)])
    distances = {("X", "A"): 30.0, ("X", "B"): 20.0}
    result = repair_cc_result(
        assignments, _unassigned("X"), _summary([("1", "A"), ("2", "B")]), distances,
        mvf=3, ttm=60, min_cc=1,
    )
    assert result.unassigned.empty
    assert result.actions.iloc[0]["action"] == "insert"
    placed = result.assignments.set_index("insee_code").loc["X"]
    assert placed["formation_id"] == "2"


def test_swap_frees_room_without_breaking_time_or_capacity():
    # Formation 1 (pivot A) est pleine ; seule elle est atteignable par X.
    # Le membre M peut partir vers la formation 2 (pivot B) en moins de ttm.
    assignments = pd.DataFrame(
        [_row("A", "1", "A", duration=0), _row("M", "1", "A", duration=40),
         _row("B", "2", "B", duration=0)]
    )
    distances = {("X", "A"): 50.0, ("X", "B"): 90.0, ("M", "A"): 40.0, ("M", "B"): 30.0}
    result = repair_cc_result(
        assignments, _unassigned("X"), _summary([("1", "A"), ("2", "B")]), distances,
        mvf=2, ttm=60, min_cc=1,
    )
    assert result.unassigned.empty
    action = result.actions.iloc[0]
    assert action["action"] == "swap_then_insert" and action["moved_insee"] == "M"
    final = result.assignments.set_index("insee_code")["formation_id"]
    assert final["M"] == "2" and final["X"] == "1"
    assert (result.summary["cc_total"] <= 2).all()


def test_impossible_commune_stays_unassigned():
    assignments = pd.DataFrame([_row("A", "1", "A", duration=0)])
    result = repair_cc_result(
        assignments, _unassigned("X"), _summary([("1", "A")]), {("X", "A"): 90.0},
        mvf=3, ttm=60, min_cc=1,
    )
    assert list(result.unassigned["insee_code"]) == ["X"]
    assert result.actions.empty


def test_new_slot_opened_when_budget_allows():
    assignments = pd.DataFrame([_row("A", "A#1", "A", duration=0)])
    unassigned = pd.concat([_unassigned("X"), _unassigned("Y")])
    distances = {("X", "A"): 90.0, ("Y", "A"): 90.0, ("Y", "X"): 10.0}
    result = repair_cc_result(
        assignments, unassigned, _summary([("A#1", "A")]), distances,
        mvf=3, ttm=60, min_cc=1, max_pc_formations=1, max_tpc_formations=1,
    )
    assert result.unassigned.empty
    assert set(result.actions["action"]) == {"new_slot"}
    new = result.summary[result.summary["pivot_insee"] == "X"].iloc[0]
    assert new["formation_source"] == "TPC" and new["cc_total"] == 2


def test_under_min_formation_takes_close_member_from_large_one():
    assignments = pd.DataFrame(
        [_row("A", "1", "A", duration=0), _row("M", "1", "A", duration=20),
         _row("N", "1", "A", duration=20), _row("B", "2", "B", duration=0)]
    )
    distances = {("M", "B"): 15.0, ("N", "B"): 50.0}
    result = repair_cc_result(
        assignments, pd.DataFrame(columns=["insee_code", "name", "cc_count"]),
        _summary([("1", "A"), ("2", "B")]), distances, mvf=5, ttm=60, min_cc=2,
    )
    loads = result.summary.set_index("formation_id")["cc_total"]
    assert loads["2"] == 2 and loads["1"] == 2
    assert result.actions.iloc[0]["moved_insee"] == "M"
