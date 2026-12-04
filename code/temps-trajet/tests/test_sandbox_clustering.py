from __future__ import annotations

import sqlite3

import pandas as pd

from travel_times import db
from travel_times.models import CityInput, RouteResult
from travel_times.sandbox_cc_optimization import (
    export_cc_optimization_diagnostics,
    export_cc_optimization_result,
    run_cc_optimization_from_db,
)
from travel_times.sandbox_cc_optimization_version22juin import (
    run_cc_optimization_version22juin_from_db,
)
from travel_times.sandbox_clustering import (
    ClusterCity,
    cluster_map_html,
    export_balanced_pc_tpc_cluster_result,
    export_pc_capacity_cluster_result,
    export_pc_tpc_fill_cluster_result,
    run_kmedoids_from_db,
    run_balanced_pc_tpc_clustering_from_db,
    run_pc_capacity_clustering_from_db,
    run_pc_capacity_clustering_with_tpc_fill_from_db,
)
from travel_times.sandbox_kmeans_version23juin import (
    export_kmeans_version23juin_result,
    kmeans_version23juin,
)


def test_kmedoids_clusters_with_missing_distances_as_unreachable() -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    db.init_db(conn)
    db.upsert_cities(
        conn,
        [
            CityInput("A", "Alpha", "PC"),
            CityInput("B", "Beta", "PC"),
            CityInput("C", "Gamma", "TPC"),
            CityInput("D", "Delta", "TPC"),
        ],
    )
    for origin, destination, duration in [
        ("A", "B", 600),
        ("B", "A", 600),
        ("C", "D", 700),
        ("D", "C", 700),
    ]:
        db.upsert_travel_time(
            conn,
            RouteResult(
                origin_insee=origin,
                destination_insee=destination,
                route_status="ok",
                duration_sec=duration,
                distance_m=10000,
            ),
        )

    result = run_kmedoids_from_db(conn, k=2, seed=1, max_iter=10)

    assert len(result.summary) == 2
    assert set(result.assignments["assignment_status"]) == {"assigned"}
    assert set(result.assignments["cluster_id"]) == {1, 2}


def test_kmeans_version23juin_clusters_travel_time_profiles(tmp_path) -> None:
    cities = [
        ClusterCity("A", "Alpha", "PC", 45.0, 5.0),
        ClusterCity("B", "Beta", "PC", 45.1, 5.1),
        ClusterCity("C", "Gamma", "TPC", 46.0, 6.0),
        ClusterCity("D", "Delta", "TPC", 46.1, 6.1),
    ]
    distances: dict[tuple[str, str], float] = {}
    for origin in ["A", "B"]:
        for destination in ["A", "B"]:
            if origin != destination:
                distances[(origin, destination)] = 10.0
        for destination in ["C", "D"]:
            distances[(origin, destination)] = 100.0
    for origin in ["C", "D"]:
        for destination in ["C", "D"]:
            if origin != destination:
                distances[(origin, destination)] = 12.0
        for destination in ["A", "B"]:
            distances[(origin, destination)] = 100.0

    result = kmeans_version23juin(cities, distances, k=2, seed=3, max_iter=20)
    assignments = result.cluster_result.assignments
    groups = {
        frozenset(group["insee_code"])
        for _, group in assignments.groupby("cluster_id", dropna=False)
    }

    assert groups == {frozenset({"A", "B"}), frozenset({"C", "D"})}
    assert "distance_to_centroid" in assignments.columns
    assert result.cluster_result.summary["size"].sum() == 4

    paths = export_kmeans_version23juin_result(result, tmp_path, k=2)
    assert paths["assignments_csv"].exists()
    assert paths["summary_csv"].exists()
    assert "Version 23 juin" in paths["map_html"].read_text(encoding="utf-8")


def test_cluster_map_html_contains_standalone_svg_points() -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    db.init_db(conn)
    db.upsert_cities(conn, [CityInput("A", "Alpha", "PC"), CityInput("B", "Beta", "PC")])
    conn.execute("UPDATE cities SET lat = 45.0, lon = 5.0 WHERE insee_code = 'A'")
    conn.execute("UPDATE cities SET lat = 46.0, lon = 6.0 WHERE insee_code = 'B'")
    conn.commit()
    db.upsert_travel_time(
        conn,
        RouteResult(
            origin_insee="A",
            destination_insee="B",
            route_status="ok",
            duration_sec=600,
            distance_m=10000,
        ),
    )

    result = run_kmedoids_from_db(conn, k=1, seed=1, max_iter=5)
    html = cluster_map_html(result.assignments, result.summary, k=1)

    assert '<svg id="map"' in html
    assert "Alpha" in html
    assert "Beta" in html
    assert "document.createElementNS" in html
    assert "data.geopf.fr/wmts" in html
    assert "GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2" in html
    assert "tileLayer" in html
    assert "zoomIn" in html
    assert "resetView" in html
    assert "max_duration_to_medoid_min" in html
    assert "tile.openstreetmap" not in html


def test_pc_capacity_clustering_uses_available_clusters_and_maps_context(tmp_path) -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    db.init_db(conn)
    db.upsert_cities(
        conn,
        [
            CityInput("A", "Alpha", "PC"),
            CityInput("B", "Beta", "PC"),
            CityInput("C", "Gamma", "PC"),
            CityInput("D", "Delta", "PC"),
            CityInput("E", "Epsilon", "PC"),
            CityInput("T1", "Tau", "TPC"),
            CityInput("T2", "Theta", "TPC"),
        ],
    )
    for index, code in enumerate(["A", "B", "C", "D", "E", "T1", "T2"]):
        conn.execute(
            "UPDATE cities SET lat = ?, lon = ? WHERE insee_code = ?",
            (45.0 + index * 0.1, 5.0 + index * 0.1, code),
        )
    for origin, destination, duration in [
        ("A", "B", 600),
        ("B", "C", 700),
        ("C", "D", 800),
        ("D", "E", 900),
    ]:
        db.upsert_travel_time(
            conn,
            RouteResult(
                origin_insee=origin,
                destination_insee=destination,
                route_status="ok",
                duration_sec=duration,
                distance_m=10000,
            ),
        )

    result = run_pc_capacity_clustering_from_db(
        conn,
        max_cluster_size=2,
        max_clusters=4,
        seed=1,
    )

    assert len(result.medoids) == 4
    assert set(result.assignments["commune_type"]) == {"PC"}
    assert result.summary["size"].max() <= 2

    paths = export_pc_capacity_cluster_result(
        conn,
        result,
        tmp_path,
        max_cluster_size=2,
    )
    html = paths["map_html"].read_text(encoding="utf-8")

    assert "context_commune" in html
    assert "#64748b" in html
    assert "Communes contexte" in html


def test_pc_clustering_can_fill_free_slots_with_some_tpc(tmp_path) -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    db.init_db(conn)
    db.upsert_cities(
        conn,
        [
            CityInput("A", "Alpha", "PC"),
            CityInput("B", "Beta", "PC"),
            CityInput("T1", "Tau", "TPC"),
            CityInput("T2", "Theta", "TPC"),
        ],
    )
    for index, code in enumerate(["A", "B", "T1", "T2"]):
        conn.execute(
            "UPDATE cities SET lat = ?, lon = ? WHERE insee_code = ?",
            (45.0 + index * 0.1, 5.0 + index * 0.1, code),
        )
    for origin, destination, duration in [
        ("A", "B", 600),
        ("T1", "A", 900),
        ("T2", "A", 5000),
        ("T2", "B", 5000),
    ]:
        db.upsert_travel_time(
            conn,
            RouteResult(
                origin_insee=origin,
                destination_insee=destination,
                route_status="ok",
                duration_sec=duration,
                distance_m=10000,
            ),
        )

    result = run_pc_capacity_clustering_with_tpc_fill_from_db(
        conn,
        max_cluster_size=3,
        max_clusters=2,
        fill_max_minutes=20,
        seed=1,
    )

    assigned_tpc = result.assignments[result.assignments["assignment_status"] == "assigned_tpc"]
    assert list(assigned_tpc["insee_code"]) == ["T1"]
    assert "T2" not in set(result.assignments["insee_code"])
    assert result.summary["size"].max() <= 3

    paths = export_pc_tpc_fill_cluster_result(
        result,
        tmp_path,
        max_cluster_size=3,
        fill_max_minutes=20,
    )
    html = paths["map_html"].read_text(encoding="utf-8")

    assert "Clusters PC + TPC" in html
    assert "Tau" in html
    assert "Theta" not in html


def test_balanced_pc_tpc_clustering_can_create_extra_tpc_cluster(tmp_path) -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    db.init_db(conn)
    db.upsert_cities(
        conn,
        [
            CityInput("A", "Alpha", "PC"),
            CityInput("B", "Beta", "PC"),
            CityInput("T1", "Tau", "TPC"),
            CityInput("T2", "Theta", "TPC"),
        ],
    )
    for index, code in enumerate(["A", "B", "T1", "T2"]):
        conn.execute(
            "UPDATE cities SET lat = ?, lon = ? WHERE insee_code = ?",
            (45.0 + index * 0.1, 5.0 + index * 0.1, code),
        )
    for origin, destination, duration in [
        ("A", "B", 600),
        ("B", "A", 600),
        ("T1", "T2", 600),
        ("T2", "T1", 600),
    ]:
        db.upsert_travel_time(
            conn,
            RouteResult(
                origin_insee=origin,
                destination_insee=destination,
                route_status="ok",
                duration_sec=duration,
                distance_m=10000,
            ),
        )

    result = run_balanced_pc_tpc_clustering_from_db(
        conn,
        max_cluster_size=2,
        min_cluster_size=2,
        overflow_allowance=1,
        max_clusters=1,
        extra_tpc_clusters=1,
        k=1,
        fill_max_minutes=20,
        seed=1,
    )

    assert len(result.medoids) == 2
    assert result.summary["size"].min() >= 2
    assert result.summary["size"].max() <= 2
    assert set(result.assignments["commune_type"]) == {"PC", "TPC"}

    paths = export_balanced_pc_tpc_cluster_result(
        result,
        tmp_path,
        max_cluster_size=2,
        min_cluster_size=2,
        fill_max_minutes=20,
    )
    html = paths["map_html"].read_text(encoding="utf-8")

    assert "Clusters equilibres PC + TPC" in html
    assert "Tau" in html
    assert "Theta" in html


def test_cc_optimization_uses_cc_capacity_and_keeps_unassigned(tmp_path) -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    db.init_db(conn)
    db.upsert_cities(
        conn,
        [
            CityInput("A", "Alpha", "PC"),
            CityInput("B", "Beta", "PC"),
            CityInput("T1", "Tau", "TPC"),
            CityInput("T2", "Theta", "TPC"),
            CityInput("T3", "Iota", "TPC"),
            CityInput("T4", "Kappa", "TPC"),
        ],
    )
    populations = {
        "A": 6001,
        "B": 2500,
        "T1": 100,
        "T2": 120,
        "T3": 130,
        "T4": 140,
    }
    for index, code in enumerate(populations):
        conn.execute(
            "UPDATE cities SET population = ?, lat = ?, lon = ? WHERE insee_code = ?",
            (populations[code], 45.0 + index * 0.1, 5.0 + index * 0.1, code),
        )
    for origin, destination, duration in [
        ("A", "B", 600),
        ("B", "A", 600),
        ("T1", "A", 900),
        ("T1", "B", 900),
        ("T2", "T3", 600),
        ("T3", "T2", 600),
    ]:
        db.upsert_travel_time(
            conn,
            RouteResult(
                origin_insee=origin,
                destination_insee=destination,
                route_status="ok",
                duration_sec=duration,
                distance_m=10000,
            ),
        )

    result = run_cc_optimization_from_db(
        conn,
        mvf=4,
        ttm=20,
        min_cc=2,
        max_pc_formations=1,
        max_tpc_formations=1,
        k=1,
        seed=1,
    )

    assert result.summary["cc_total"].max() <= 4
    assert int(result.assignments[result.assignments["insee_code"] == "A"]["cc_count"].iloc[0]) == 2
    assert set(result.assignments["assignment_status"]) == {
        "assigned_pc",
        "assigned_tpc_fill",
        "assigned_tpc_pivot",
    }
    assert set(result.unassigned["insee_code"]) == {"T4"}
    assert int((result.summary["formation_source"] == "TPC").sum()) == 1

    paths = export_cc_optimization_result(
        result,
        tmp_path,
        mvf=4,
        ttm=20,
        min_cc=2,
        max_pc_formations=1,
        max_tpc_formations=1,
    )
    html = paths["map_html"].read_text(encoding="utf-8")

    assert "Optimisation CC heuristique" in html
    assert "Kappa" in html
    assert paths["unassigned_csv"].exists()


def test_cc_optimization_version22juin_restricts_pivots_and_keeps_impossible_tpc_unassigned(
) -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    db.init_db(conn)
    db.upsert_cities(
        conn,
        [
            CityInput("A", "Alpha", "PC"),
            CityInput("B", "Beta", "PC"),
            CityInput("C", "Gamma", "PC"),
            CityInput("D", "Delta", "PC"),
            CityInput("T1", "Tau", "TPC"),
        ],
    )
    populations = {
        "A": 6001,
        "B": 6001,
        "C": 800,
        "D": 700,
        "T1": 100,
    }
    for index, code in enumerate(populations):
        conn.execute(
            "UPDATE cities SET population = ?, lat = ?, lon = ? WHERE insee_code = ?",
            (populations[code], 45.0 + index * 0.1, 5.0 + index * 0.1, code),
        )
    for origin, destination, duration in [
        ("A", "B", 600),
        ("B", "A", 600),
        ("C", "A", 900),
        ("C", "B", 900),
        ("D", "A", 900),
        ("D", "B", 900),
        ("T1", "A", 300),
        ("T1", "B", 300),
    ]:
        db.upsert_travel_time(
            conn,
            RouteResult(
                origin_insee=origin,
                destination_insee=destination,
                route_status="ok",
                duration_sec=duration,
                distance_m=10000,
            ),
        )

    result = run_cc_optimization_version22juin_from_db(
        conn,
        mvf=6,
        ttm=20,
        min_cc=6,
        min_pivot_population=1500,
        max_pc_formations=2,
        k=1,
        seed=1,
        symmetrize=False,
    )

    assert set(result.assignments["commune_type"]) == {"PC"}
    assert "T1" not in set(result.assignments["insee_code"])
    assert set(result.summary["pivot_insee"]) <= {"A", "B"}
    for pivot in result.summary["pivot_insee"]:
        pivot_rows = result.assignments[
            (result.assignments["insee_code"] == pivot)
            & (result.assignments["medoid_insee"] == pivot)
        ]
        assert not pivot_rows.empty
        assert pivot_rows["duration_to_medoid_min"].astype(float).min() == 0.0
    assert result.summary["cc_total"].min() >= 6
    assert "tpc_no_valid_group_or_pc_capacity_version22juin" in set(result.unassigned["reason"])


def test_cc_optimization_version22juin_groups_tpc_then_fills_pc_slots() -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    db.init_db(conn)
    db.upsert_cities(
        conn,
        [
            CityInput("A", "Alpha", "PC"),
            CityInput("C", "Gamma", "PC"),
            CityInput("D", "Delta", "PC"),
            CityInput("T1", "Tau", "TPC"),
            CityInput("T2", "Theta", "TPC"),
            CityInput("T3", "Iota", "TPC"),
        ],
    )
    populations = {
        "A": 6001,
        "C": 800,
        "D": 700,
        "T1": 100,
        "T2": 500,
        "T3": 120,
    }
    for index, code in enumerate(populations):
        conn.execute(
            "UPDATE cities SET population = ?, lat = ?, lon = ? WHERE insee_code = ?",
            (populations[code], 45.0 + index * 0.1, 5.0 + index * 0.1, code),
        )
    for origin, destination, duration in [
        ("C", "A", 600),
        ("D", "A", 700),
        ("T1", "T2", 500),
        ("T2", "T1", 600),
        ("T3", "A", 800),
    ]:
        db.upsert_travel_time(
            conn,
            RouteResult(
                origin_insee=origin,
                destination_insee=destination,
                route_status="ok",
                duration_sec=duration,
                distance_m=10000,
            ),
        )

    result = run_cc_optimization_version22juin_from_db(
        conn,
        mvf=6,
        ttm=20,
        min_cc=2,
        min_pivot_population=1500,
        max_pc_formations=1,
        k=1,
        seed=1,
        symmetrize=False,
    )

    tpc_summary = result.summary[result.summary["formation_source"] == "TPC_VERSION22JUIN"]
    assert list(tpc_summary["pivot_insee"]) == ["T2"]
    assert {"T1", "T2", "T3"} <= set(result.assignments["insee_code"])
    t3_row = result.assignments[result.assignments["insee_code"] == "T3"].iloc[0]
    assert t3_row["formation_source"] == "PC_VERSION22JUIN"
    assert t3_row["assignment_status"] == "assigned_tpc_version22juin_pc_fill"


def test_cc_optimization_diagnostics_explains_unassigned_communes(tmp_path) -> None:
    prefix = "cc_optimization_ttm60min_mvf4_mincc2"
    pd.DataFrame(
        [
            {
                "cluster_id": 1,
                "formation_id": "A#1",
                "formation_source": "PC",
                "pivot_insee": "A",
                "pivot_name": "Alpha",
                "pivot_type": "PC",
                "slot_index": 1,
                "size": 2,
                "cc_total": 4,
                "mvf": 4,
                "min_cc": 2,
                "fill_rate": 1.0,
                "avg_duration_to_medoid_min": 10,
                "max_duration_to_medoid_min": 20,
                "ttm": 60,
                "under_min_cc": False,
                "over_capacity": False,
            },
            {
                "cluster_id": 2,
                "formation_id": "B#1",
                "formation_source": "PC",
                "pivot_insee": "B",
                "pivot_name": "Beta",
                "pivot_type": "PC",
                "slot_index": 1,
                "size": 1,
                "cc_total": 1,
                "mvf": 4,
                "min_cc": 2,
                "fill_rate": 0.25,
                "avg_duration_to_medoid_min": 0,
                "max_duration_to_medoid_min": 0,
                "ttm": 60,
                "under_min_cc": True,
                "over_capacity": False,
            },
        ]
    ).to_csv(tmp_path / f"{prefix}_summary.csv", index=False)
    pd.DataFrame(
        [
            {
                "insee_code": "A",
                "name": "Alpha",
                "commune_type": "PC",
                "cc_count": 2,
                "cluster_id": 1,
                "formation_id": "A#1",
                "medoid_name": "Alpha",
                "duration_to_medoid_min": 0,
                "assignment_status": "assigned_pc",
            },
            {
                "insee_code": "B",
                "name": "Beta",
                "commune_type": "PC",
                "cc_count": 1,
                "cluster_id": 2,
                "formation_id": "B#1",
                "medoid_name": "Beta",
                "duration_to_medoid_min": 0,
                "assignment_status": "assigned_pc",
            },
        ]
    ).to_csv(tmp_path / f"{prefix}_assignments.csv", index=False)
    pd.DataFrame(
        [
            {
                "insee_code": "T1",
                "name": "Tau",
                "commune_type": "TPC",
                "population": 100,
                "cc_count": 1,
                "best_known_pivot_insee": "A",
                "best_known_pivot_name": "Alpha",
                "best_known_duration_min": 30,
                "ttm": 60,
                "reason": "best_over_ttm_or_capacity",
            },
            {
                "insee_code": "T2",
                "name": "Theta",
                "commune_type": "TPC",
                "population": 100,
                "cc_count": 1,
                "best_known_pivot_insee": "B",
                "best_known_pivot_name": "Beta",
                "best_known_duration_min": 20,
                "ttm": 60,
                "reason": "best_over_ttm_or_capacity",
            },
        ]
    ).to_csv(tmp_path / f"{prefix}_unassigned.csv", index=False)
    pd.DataFrame(columns=["origin_insee"]).to_csv(
        tmp_path / f"{prefix}_missing_routes.csv",
        index=False,
    )
    sparse_path = tmp_path / "travel_times_sparse.csv"
    pd.DataFrame(
        [
            {
                "origin_insee": "T1",
                "destination_insee": "A",
                "duration_min": 30,
                "route_status": "ok",
            },
            {
                "origin_insee": "T2",
                "destination_insee": "B",
                "duration_min": 20,
                "route_status": "ok",
            },
        ]
    ).to_csv(sparse_path, index=False)

    paths = export_cc_optimization_diagnostics(
        tmp_path,
        mvf=4,
        ttm=60,
        min_cc=2,
        sparse_path=sparse_path,
    )

    diagnostics = pd.read_csv(paths["unassigned_csv"])
    reasons = dict(zip(diagnostics["insee_code"], diagnostics["diagnostic_reason"]))

    assert reasons["T1"] == "capacity_full_within_ttm"
    assert reasons["T2"] == "feasible_slot_exists"
    assert paths["ods"].exists()
