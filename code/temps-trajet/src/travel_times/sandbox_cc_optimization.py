from __future__ import annotations

import re
import sqlite3
import unicodedata
from dataclasses import dataclass, field
from math import ceil, inf, isfinite
from pathlib import Path
from typing import Any

import pandas as pd

from travel_times.io_ods import normalize_insee, write_ods
from travel_times.sandbox_clustering import (
    ClusterCity,
    _distance as _duration_between,
    _fetch_duration_distances as _fetch_route_minutes,
    _threshold_label,
    cluster_map_html,
    kmedoids_travel_times,
)


@dataclass(frozen=True)
class CcCity:
    insee_code: str
    name: str
    commune_type: str
    cc_count: int
    population: int | None = None
    lat: float | None = None
    lon: float | None = None
    population_source: str = "missing"


@dataclass
class FormationSlot:
    cluster_id: int
    pivot: CcCity
    slot_index: int
    formation_source: str
    cc_total: int = 0
    member_count: int = 0
    durations: list[float] = field(default_factory=list)

    @property
    def formation_id(self) -> str:
        return f"{self.pivot.insee_code}#{self.slot_index}"


@dataclass(frozen=True)
class CcOptimizationResult:
    assignments: pd.DataFrame
    summary: pd.DataFrame
    unassigned: pd.DataFrame
    missing_routes: pd.DataFrame
    tested_k: int
    iterations: int


def run_cc_optimization_from_db(
    conn: sqlite3.Connection,
    *,
    population_path: Path | None = None,
    population_sheet_name: str | int | None = None,
    mvf: int = 12,
    ttm: float = 60.0,
    min_cc: int = 5,
    max_pc_formations: int = 50,
    max_tpc_formations: int = 5,
    k: int | None = None,
    max_iter: int = 30,
    seed: int = 42,
    symmetrize: bool = True,
    missing_penalty_multiplier: float = 10.0,
) -> CcOptimizationResult:
    if mvf <= 0:
        raise ValueError("mvf must be strictly positive")
    if ttm <= 0:
        raise ValueError("ttm must be strictly positive")
    if min_cc <= 0:
        raise ValueError("min_cc must be strictly positive")
    if max_pc_formations <= 0:
        raise ValueError("max_pc_formations must be strictly positive")
    if max_tpc_formations < 0:
        raise ValueError("max_tpc_formations cannot be negative")

    cities = _fetch_cc_cities(conn, population_path, population_sheet_name)
    pc_cities = [city for city in cities if city.commune_type == "PC"]
    tpc_cities = [city for city in cities if city.commune_type == "TPC"]
    if not pc_cities:
        raise ValueError("No PC city available for CC optimization")

    min_possible_formations = ceil(sum(city.cc_count for city in pc_cities) / mvf)
    if min_possible_formations > max_pc_formations:
        raise ValueError(
            "PC capacity is infeasible: "
            f"{sum(city.cc_count for city in pc_cities)} CC require at least "
            f"{min_possible_formations} formations with mvf={mvf}"
        )

    all_distances = _fetch_route_minutes(conn, max_minutes=None, symmetrize=symmetrize)
    threshold_distances = _fetch_route_minutes(conn, max_minutes=ttm, symmetrize=symmetrize)
    k_values = _k_values(k, min_possible_formations, max_pc_formations, len(pc_cities))
    best_result: CcOptimizationResult | None = None
    best_score: tuple[float, ...] | None = None

    for index, cluster_count in enumerate(k_values):
        pc_result = kmedoids_travel_times(
            [_cluster_city(city) for city in pc_cities],
            threshold_distances,
            k=cluster_count,
            max_iter=max_iter,
            seed=seed + index,
            missing_penalty_multiplier=missing_penalty_multiplier,
        )
        assignment_rows, slots, pc_unassigned = _build_pc_formation_slots(
            pc_result.assignments,
            pc_cities,
            threshold_distances,
            mvf=mvf,
        )
        if len(slots) > max_pc_formations:
            continue

        assigned_tpc = _fill_pc_slots_with_tpc(
            assignment_rows,
            slots,
            tpc_cities,
            all_distances,
            mvf=mvf,
            min_cc=min_cc,
            ttm=ttm,
        )
        _create_tpc_formation_slots(
            assignment_rows,
            slots,
            [city for city in tpc_cities if city.insee_code not in assigned_tpc],
            all_distances,
            mvf=mvf,
            min_cc=min_cc,
            ttm=ttm,
            max_tpc_formations=max_tpc_formations,
        )

        assignments = pd.DataFrame(assignment_rows, columns=_assignment_columns())
        summary = _summary_from_slots(slots, assignments, mvf=mvf, min_cc=min_cc, ttm=ttm)
        assigned_codes = set(assignments["insee_code"]) if not assignments.empty else set()
        unassigned_cities = [
            city for city in [*pc_unassigned, *tpc_cities] if city.insee_code not in assigned_codes
        ]
        unassigned = _unassigned_df(unassigned_cities, slots, all_distances, ttm)
        missing_routes = _missing_routes_df(unassigned_cities, slots, all_distances)
        result = CcOptimizationResult(
            assignments=assignments,
            summary=summary,
            unassigned=unassigned,
            missing_routes=missing_routes,
            tested_k=cluster_count,
            iterations=pc_result.iterations,
        )
        score = _cc_score(result)
        if best_score is None or score < best_score:
            best_score = score
            best_result = result

    if best_result is None:
        raise ValueError("No CC optimization candidate could satisfy the PC formation limit")
    return best_result


def export_cc_optimization_result(
    result: CcOptimizationResult,
    output_dir: Path,
    *,
    mvf: int,
    ttm: float,
    min_cc: int,
    max_pc_formations: int,
    max_tpc_formations: int,
) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    ttm_label = _threshold_label(ttm)
    prefix = f"cc_optimization_ttm{ttm_label}min_mvf{mvf}_mincc{min_cc}"
    paths = {
        "assignments_csv": output_dir / f"{prefix}_assignments.csv",
        "summary_csv": output_dir / f"{prefix}_summary.csv",
        "unassigned_csv": output_dir / f"{prefix}_unassigned.csv",
        "missing_routes_csv": output_dir / f"{prefix}_missing_routes.csv",
        "ods": output_dir / f"{prefix}.ods",
        "map_html": output_dir / f"{prefix}_map.html",
    }
    result.assignments.to_csv(paths["assignments_csv"], index=False)
    result.summary.to_csv(paths["summary_csv"], index=False)
    result.unassigned.to_csv(paths["unassigned_csv"], index=False)
    result.missing_routes.to_csv(paths["missing_routes_csv"], index=False)
    write_ods(
        paths["ods"],
        {
            "assignments": result.assignments,
            "summary": result.summary,
            "unassigned": result.unassigned,
            "missing_routes": result.missing_routes,
        },
    )
    map_assignments = _map_assignments(result.assignments, result.unassigned)
    paths["map_html"].write_text(
        cluster_map_html(
            map_assignments,
            _map_summary(result.summary),
            k=len(result.summary),
            title=f"Optimisation CC heuristique - ttm {ttm:g} min",
            description=(
                "Heuristique sandbox : pivots PC en priorite, capacite en CC, "
                f"mvf={mvf}, min={min_cc} CC, maximum {max_pc_formations} "
                f"formations PC et {max_tpc_formations} formations TPC."
            ),
        ),
        encoding="utf-8",
    )
    return paths


def export_cc_optimization_diagnostics(
    output_dir: Path,
    *,
    mvf: int,
    ttm: float,
    min_cc: int,
    sparse_path: Path,
    compare_mvf: int | None = None,
    top_options: int = 10,
) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    data = _load_cc_export(output_dir, mvf=mvf, ttm=ttm, min_cc=min_cc)
    routes = _load_route_minutes(sparse_path)
    overview = _overview_df(data)
    formations = _formation_diagnostics_df(data.summary, data.assignments)
    unassigned = _unassigned_diagnostics_df(
        data.unassigned,
        data.summary,
        routes,
        ttm=ttm,
    )
    refused_options = _refused_options_df(
        data.unassigned,
        data.summary,
        routes,
        ttm=ttm,
        top_options=top_options,
    )
    potential_tpc_groups = _potential_tpc_groups_df(
        data.unassigned,
        routes,
        ttm=ttm,
        mvf=mvf,
        min_cc=min_cc,
    )
    sheets = {
        "overview": overview,
        "formations": formations,
        "unassigned": unassigned,
        "refused_options": refused_options,
        "potential_tpc_groups": potential_tpc_groups,
    }
    if compare_mvf is not None:
        compare_data = _load_cc_export(output_dir, mvf=compare_mvf, ttm=ttm, min_cc=min_cc)
        sheets["comparison"] = _comparison_df(data, compare_data, mvf=mvf, compare_mvf=compare_mvf)

    ttm_label = _threshold_label(ttm)
    prefix = f"cc_diagnostics_ttm{ttm_label}min_mvf{mvf}_mincc{min_cc}"
    paths = {
        "ods": output_dir / f"{prefix}.ods",
        "overview_csv": output_dir / f"{prefix}_overview.csv",
        "formations_csv": output_dir / f"{prefix}_formations.csv",
        "unassigned_csv": output_dir / f"{prefix}_unassigned.csv",
        "refused_options_csv": output_dir / f"{prefix}_refused_options.csv",
        "potential_tpc_groups_csv": output_dir / f"{prefix}_potential_tpc_groups.csv",
    }
    if compare_mvf is not None:
        paths["comparison_csv"] = output_dir / f"{prefix}_comparison_mvf{compare_mvf}.csv"

    overview.to_csv(paths["overview_csv"], index=False)
    formations.to_csv(paths["formations_csv"], index=False)
    unassigned.to_csv(paths["unassigned_csv"], index=False)
    refused_options.to_csv(paths["refused_options_csv"], index=False)
    potential_tpc_groups.to_csv(paths["potential_tpc_groups_csv"], index=False)
    if compare_mvf is not None:
        sheets["comparison"].to_csv(paths["comparison_csv"], index=False)
    write_ods(paths["ods"], sheets)
    return paths


@dataclass(frozen=True)
class _CcExportData:
    assignments: pd.DataFrame
    summary: pd.DataFrame
    unassigned: pd.DataFrame
    missing_routes: pd.DataFrame


def _load_cc_export(output_dir: Path, *, mvf: int, ttm: float, min_cc: int) -> _CcExportData:
    ttm_label = _threshold_label(ttm)
    prefix = f"cc_optimization_ttm{ttm_label}min_mvf{mvf}_mincc{min_cc}"
    paths = {
        "assignments": output_dir / f"{prefix}_assignments.csv",
        "summary": output_dir / f"{prefix}_summary.csv",
        "unassigned": output_dir / f"{prefix}_unassigned.csv",
        "missing_routes": output_dir / f"{prefix}_missing_routes.csv",
    }
    missing = [str(path) for path in paths.values() if not path.exists()]
    if missing:
        raise ValueError("Exports d'optimisation introuvables: " + ", ".join(missing))
    return _CcExportData(
        assignments=pd.read_csv(paths["assignments"], dtype=str),
        summary=pd.read_csv(paths["summary"], dtype=str),
        unassigned=pd.read_csv(paths["unassigned"], dtype=str),
        missing_routes=pd.read_csv(paths["missing_routes"], dtype=str),
    )


def _load_route_minutes(path: Path) -> dict[tuple[str, str], float]:
    if not path.exists():
        raise ValueError(f"Export sparse introuvable: {path}")
    routes = pd.read_csv(path, dtype=str)
    lookup: dict[tuple[str, str], float] = {}
    for row in routes.itertuples(index=False):
        if getattr(row, "route_status") != "ok":
            continue
        duration = _to_float(getattr(row, "duration_min"))
        if duration is None:
            continue
        origin = str(getattr(row, "origin_insee"))
        destination = str(getattr(row, "destination_insee"))
        _set_lookup_min(lookup, origin, destination, duration)
        _set_lookup_min(lookup, destination, origin, duration)
    return lookup


def _set_lookup_min(
    lookup: dict[tuple[str, str], float],
    origin: str,
    destination: str,
    duration: float,
) -> None:
    current = lookup.get((origin, destination), inf)
    if duration < current:
        lookup[(origin, destination)] = duration


def _overview_df(data: _CcExportData) -> pd.DataFrame:
    summary = data.summary
    assignments = data.assignments
    unassigned = data.unassigned
    durations = _numeric_series(assignments, "duration_to_medoid_min")
    cc_totals = _numeric_series(summary, "cc_total")
    mvf_values = _numeric_series(summary, "mvf")
    free_cc = mvf_values - cc_totals
    return pd.DataFrame(
        [
            {
                "formations": len(summary),
                "pc_formations": _count_value(summary, "formation_source", "PC"),
                "tpc_formations": _count_value(summary, "formation_source", "TPC"),
                "assigned_communes": len(assignments),
                "assigned_pc": _count_value(assignments, "commune_type", "PC"),
                "assigned_tpc": _count_value(assignments, "commune_type", "TPC"),
                "assigned_cc": int(_numeric_series(assignments, "cc_count").sum()),
                "unassigned_communes": len(unassigned),
                "unassigned_pc": _count_value(unassigned, "commune_type", "PC"),
                "unassigned_tpc": _count_value(unassigned, "commune_type", "TPC"),
                "full_formations": int((free_cc == 0).sum()),
                "free_formations": int((free_cc > 0).sum()),
                "free_cc_total": int(free_cc.sum()),
                "under_min_formations": int(_bool_series(summary, "under_min_cc").sum()),
                "over_capacity_formations": int(_bool_series(summary, "over_capacity").sum()),
                "avg_duration_min": _round_or_none(durations.mean()),
                "max_duration_min": _round_or_none(durations.max()),
                "assignments_over_45_min": int((durations > 45).sum()),
                "assignments_over_55_min": int((durations > 55).sum()),
                "assignments_over_60_min": int((durations > 60).sum()),
            }
        ]
    )


def _formation_diagnostics_df(summary: pd.DataFrame, assignments: pd.DataFrame) -> pd.DataFrame:
    result = summary.copy()
    result["cc_total_num"] = _numeric_series(result, "cc_total")
    result["mvf_num"] = _numeric_series(result, "mvf")
    result["min_cc_num"] = _numeric_series(result, "min_cc")
    result["free_cc"] = result["mvf_num"] - result["cc_total_num"]
    result["assignments_over_45_min"] = 0
    result["assignments_over_55_min"] = 0
    result["assignments_over_60_min"] = 0
    for formation_id, cluster in assignments.groupby("formation_id", dropna=False):
        durations = _numeric_series(cluster, "duration_to_medoid_min")
        mask = result["formation_id"] == formation_id
        result.loc[mask, "assignments_over_45_min"] = int((durations > 45).sum())
        result.loc[mask, "assignments_over_55_min"] = int((durations > 55).sum())
        result.loc[mask, "assignments_over_60_min"] = int((durations > 60).sum())
    max_duration = _numeric_series(result, "max_duration_to_medoid_min")
    result["diagnostic_flags"] = [
        _formation_flags(row, max_duration.loc[index])
        for index, row in result.iterrows()
    ]
    return result.drop(columns=["cc_total_num", "mvf_num", "min_cc_num"])


def _formation_flags(row: pd.Series, max_duration: float) -> str:
    flags: list[str] = []
    if _to_float(row.get("cc_total")) is not None and _to_float(row.get("min_cc")) is not None:
        if float(row["cc_total"]) < float(row["min_cc"]):
            flags.append("under_min_cc")
    if _to_float(row.get("fill_rate")) is not None and float(row["fill_rate"]) < 0.5:
        flags.append("low_fill_rate")
    if isfinite(max_duration) and max_duration > 55:
        flags.append("near_ttm")
    if _to_float(row.get("cc_total")) == _to_float(row.get("mvf")):
        flags.append("full")
    return ";".join(flags) or "ok"


def _unassigned_diagnostics_df(
    unassigned: pd.DataFrame,
    summary: pd.DataFrame,
    routes: dict[tuple[str, str], float],
    *,
    ttm: float,
) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for city in unassigned.itertuples(index=False):
        options = _slot_options(city, summary, routes, ttm=ttm)
        best = _first_option(options)
        best_feasible = _first_option(
            [option for option in options if option["option_status"] == "feasible"]
        )
        best_under_ttm = _first_option([option for option in options if option["under_ttm"]])
        best_free = _first_option([option for option in options if option["has_capacity"]])
        rows.append(
            {
                "insee_code": city.insee_code,
                "name": city.name,
                "commune_type": city.commune_type,
                "population": getattr(city, "population", None),
                "cc_count": getattr(city, "cc_count", None),
                "diagnostic_reason": _unassigned_reason(options),
                "best_known_formation": _option_value(best, "formation_id"),
                "best_known_pivot": _option_value(best, "pivot_name"),
                "best_known_duration_min": _option_value(best, "duration_min"),
                "best_known_free_cc": _option_value(best, "free_cc"),
                "best_under_ttm_formation": _option_value(best_under_ttm, "formation_id"),
                "best_under_ttm_pivot": _option_value(best_under_ttm, "pivot_name"),
                "best_under_ttm_duration_min": _option_value(best_under_ttm, "duration_min"),
                "best_under_ttm_free_cc": _option_value(best_under_ttm, "free_cc"),
                "best_free_formation": _option_value(best_free, "formation_id"),
                "best_free_pivot": _option_value(best_free, "pivot_name"),
                "best_free_duration_min": _option_value(best_free, "duration_min"),
                "best_free_free_cc": _option_value(best_free, "free_cc"),
                "best_feasible_formation": _option_value(best_feasible, "formation_id"),
                "best_feasible_pivot": _option_value(best_feasible, "pivot_name"),
                "best_feasible_duration_min": _option_value(best_feasible, "duration_min"),
                "known_options_count": len(options),
                "under_ttm_options_count": sum(1 for option in options if option["under_ttm"]),
                "free_options_count": sum(1 for option in options if option["has_capacity"]),
                "feasible_options_count": sum(
                    1 for option in options if option["option_status"] == "feasible"
                ),
            }
        )
    return pd.DataFrame(rows)


def _refused_options_df(
    unassigned: pd.DataFrame,
    summary: pd.DataFrame,
    routes: dict[tuple[str, str], float],
    *,
    ttm: float,
    top_options: int,
) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for city in unassigned.itertuples(index=False):
        options = _slot_options(city, summary, routes, ttm=ttm)
        for rank, option in enumerate(options[:top_options], start=1):
            rows.append(
                {
                    "insee_code": city.insee_code,
                    "name": city.name,
                    "commune_type": city.commune_type,
                    "cc_count": getattr(city, "cc_count", None),
                    "option_rank": rank,
                    **option,
                }
            )
    return pd.DataFrame(rows)


def _slot_options(
    city: Any,
    summary: pd.DataFrame,
    routes: dict[tuple[str, str], float],
    *,
    ttm: float,
) -> list[dict[str, object]]:
    cc_count = int(getattr(city, "cc_count", 1))
    options: list[dict[str, object]] = []
    for slot in summary.itertuples(index=False):
        duration = routes.get((str(city.insee_code), str(slot.pivot_insee)))
        if duration is None:
            continue
        cc_total = int(slot.cc_total)
        mvf = int(slot.mvf)
        free_cc = mvf - cc_total
        under_ttm = duration <= ttm
        has_capacity = free_cc >= cc_count
        status = "feasible"
        if not under_ttm:
            status = "over_ttm"
        elif not has_capacity:
            status = "capacity_full"
        options.append(
            {
                "formation_id": slot.formation_id,
                "formation_source": slot.formation_source,
                "pivot_insee": slot.pivot_insee,
                "pivot_name": slot.pivot_name,
                "duration_min": round(duration, 2),
                "cc_total": cc_total,
                "mvf": mvf,
                "free_cc": free_cc,
                "under_ttm": under_ttm,
                "has_capacity": has_capacity,
                "option_status": status,
            }
        )
    options.sort(key=lambda option: (float(option["duration_min"]), str(option["formation_id"])))
    return options


def _unassigned_reason(options: list[dict[str, object]]) -> str:
    if not options:
        return "missing_all_routes"
    if any(option["option_status"] == "feasible" for option in options):
        return "feasible_slot_exists"
    if any(option["under_ttm"] for option in options):
        return "capacity_full_within_ttm"
    if any(option["has_capacity"] for option in options):
        return "free_capacity_over_ttm"
    return "over_ttm_and_capacity_full"


def _potential_tpc_groups_df(
    unassigned: pd.DataFrame,
    routes: dict[tuple[str, str], float],
    *,
    ttm: float,
    mvf: int,
    min_cc: int,
) -> pd.DataFrame:
    remaining = {row.insee_code: row for row in unassigned.itertuples(index=False)}
    groups: list[dict[str, object]] = []
    group_id = 1
    while True:
        best_pivot = None
        best_members: list[tuple[Any, float]] = []
        for pivot in remaining.values():
            members = _reachable_unassigned_members(pivot, remaining.values(), routes, ttm, mvf)
            if _members_cc_total(members) < min_cc:
                continue
            if len(members) > len(best_members):
                best_pivot = pivot
                best_members = members
        if best_pivot is None:
            break
        groups.append(
            {
                "suggested_group_id": group_id,
                "pivot_insee": best_pivot.insee_code,
                "pivot_name": best_pivot.name,
                "size": len(best_members),
                "cc_total": _members_cc_total(best_members),
                "max_duration_min": round(max(duration for _, duration in best_members), 2),
                "avg_duration_min": round(
                    sum(duration for _, duration in best_members) / len(best_members),
                    2,
                ),
                "members": " | ".join(member.name for member, _ in best_members),
            }
        )
        for member, _ in best_members:
            remaining.pop(member.insee_code, None)
        group_id += 1
    return pd.DataFrame(groups)


def _reachable_unassigned_members(
    pivot: Any,
    candidates: Any,
    routes: dict[tuple[str, str], float],
    ttm: float,
    mvf: int,
) -> list[tuple[Any, float]]:
    reachable: list[tuple[float, str, Any]] = []
    for city in candidates:
        duration = 0.0 if city.insee_code == pivot.insee_code else routes.get(
            (str(city.insee_code), str(pivot.insee_code)),
            inf,
        )
        if isfinite(duration) and duration <= ttm:
            reachable.append((duration, str(city.insee_code), city))
    reachable.sort()
    members: list[tuple[Any, float]] = []
    cc_total = 0
    for duration, _, city in reachable:
        cc_count = int(getattr(city, "cc_count", 1))
        if cc_total + cc_count > mvf:
            continue
        members.append((city, duration))
        cc_total += cc_count
    return members


def _members_cc_total(members: list[tuple[Any, float]]) -> int:
    return sum(int(getattr(member, "cc_count", 1)) for member, _ in members)


def _comparison_df(
    current: _CcExportData,
    compare: _CcExportData,
    *,
    mvf: int,
    compare_mvf: int,
) -> pd.DataFrame:
    current_rows = _assignment_state_by_code(current)
    compare_rows = _assignment_state_by_code(compare)
    codes = sorted(set(current_rows) | set(compare_rows))
    rows: list[dict[str, object]] = []
    for code in codes:
        current_row = current_rows.get(code, {})
        compare_row = compare_rows.get(code, {})
        current_assigned = bool(current_row.get("assigned"))
        compare_assigned = bool(compare_row.get("assigned"))
        if compare_assigned and current_assigned:
            status = (
                "still_assigned_same_formation"
                if current_row.get("formation_id") == compare_row.get("formation_id")
                else "still_assigned_moved"
            )
        elif compare_assigned and not current_assigned:
            status = "lost_in_current"
        elif not compare_assigned and current_assigned:
            status = "recovered_in_current"
        else:
            status = "still_unassigned"
        rows.append(
            {
                "insee_code": code,
                "name": current_row.get("name") or compare_row.get("name"),
                "commune_type": current_row.get("commune_type") or compare_row.get("commune_type"),
                "current_mvf": mvf,
                "compare_mvf": compare_mvf,
                "change_status": status,
                "current_assigned": current_assigned,
                "compare_assigned": compare_assigned,
                "current_formation": current_row.get("formation_id"),
                "compare_formation": compare_row.get("formation_id"),
                "current_pivot": current_row.get("medoid_name"),
                "compare_pivot": compare_row.get("medoid_name"),
                "current_duration_min": current_row.get("duration_to_medoid_min"),
                "compare_duration_min": compare_row.get("duration_to_medoid_min"),
                "current_reason": current_row.get("reason"),
                "compare_reason": compare_row.get("reason"),
            }
        )
    return pd.DataFrame(rows)


def _assignment_state_by_code(data: _CcExportData) -> dict[str, dict[str, object]]:
    rows: dict[str, dict[str, object]] = {}
    for row in data.assignments.itertuples(index=False):
        rows[str(row.insee_code)] = {
            "assigned": True,
            "name": row.name,
            "commune_type": row.commune_type,
            "formation_id": row.formation_id,
            "medoid_name": row.medoid_name,
            "duration_to_medoid_min": row.duration_to_medoid_min,
            "reason": None,
        }
    for row in data.unassigned.itertuples(index=False):
        rows[str(row.insee_code)] = {
            "assigned": False,
            "name": row.name,
            "commune_type": row.commune_type,
            "formation_id": None,
            "medoid_name": getattr(row, "best_known_pivot_name", None),
            "duration_to_medoid_min": getattr(row, "best_known_duration_min", None),
            "reason": getattr(row, "reason", None),
        }
    return rows


def _first_option(options: list[dict[str, object]]) -> dict[str, object] | None:
    return options[0] if options else None


def _option_value(option: dict[str, object] | None, key: str) -> object:
    if option is None:
        return None
    return option.get(key)


def _count_value(df: pd.DataFrame, column: str, value: str) -> int:
    if column not in df:
        return 0
    return int((df[column] == value).sum())


def _numeric_series(df: pd.DataFrame, column: str) -> pd.Series:
    if column not in df:
        return pd.Series(dtype="float64")
    return pd.to_numeric(df[column], errors="coerce")


def _bool_series(df: pd.DataFrame, column: str) -> pd.Series:
    if column not in df:
        return pd.Series(dtype="bool")
    return df[column].astype(str).str.lower().isin({"true", "1", "yes"})


def _to_float(value: object) -> float | None:
    if value is None or pd.isna(value):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _fetch_cc_cities(
    conn: sqlite3.Connection,
    population_path: Path | None,
    population_sheet_name: str | int | None,
) -> list[CcCity]:
    population_by_insee = _read_population_ods(population_path, population_sheet_name)
    rows = conn.execute(
        """
        SELECT insee_code, name, commune_type, population, lat, lon
        FROM cities
        WHERE commune_type IN ('PC', 'TPC')
        ORDER BY name, insee_code
        """
    ).fetchall()
    cities: list[CcCity] = []
    for row in rows:
        code = row["insee_code"]
        population, source = population_by_insee.get(code, (row["population"], "sqlite"))
        population_int = _optional_int(population)
        cities.append(
            CcCity(
                insee_code=code,
                name=row["name"],
                commune_type=row["commune_type"],
                cc_count=_cc_count(population_int),
                population=population_int,
                lat=row["lat"],
                lon=row["lon"],
                population_source=source if population_int is not None else "missing_default_cc1",
            )
        )
    return cities


def _read_population_ods(
    population_path: Path | None,
    sheet_name: str | int | None,
) -> dict[str, tuple[int | None, str]]:
    if population_path is None or not population_path.exists():
        return {}
    selected_sheet = 0 if sheet_name is None else sheet_name
    df = pd.read_excel(population_path, engine="odf", dtype=str, sheet_name=selected_sheet)
    normalized = {_normalize_header(column): column for column in df.columns}
    insee_column = normalized.get("code_commune") or normalized.get("code_insee")
    population_column = (
        normalized.get("population_2023")
        or normalized.get("population")
        or normalized.get("pop")
    )
    if insee_column is None or population_column is None:
        return {}
    populations: dict[str, tuple[int | None, str]] = {}
    for _, row in df.iterrows():
        code = normalize_insee(row[insee_column])
        if not code:
            continue
        populations[code] = (_optional_int(row[population_column]), str(population_path))
    return populations


def _normalize_header(value: Any) -> str:
    text = "" if value is None else str(value)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = text.strip().lower()
    text = re.sub(r"[^a-z0-9]+", "_", text)
    return text.strip("_")


def _optional_int(value: Any) -> int | None:
    if value is None or pd.isna(value):
        return None
    text = str(value).replace("\u202f", "").replace(" ", "").strip()
    text = text.replace(",", ".")
    if not text:
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def _cc_count(population: int | None) -> int:
    if population is None:
        return 1
    return 2 if population > 5000 else 1


def _cluster_city(city: CcCity) -> ClusterCity:
    return ClusterCity(
        insee_code=city.insee_code,
        name=city.name,
        commune_type=city.commune_type,
        lat=city.lat,
        lon=city.lon,
    )


def _k_values(
    k: int | None,
    min_possible_formations: int,
    max_pc_formations: int,
    pc_count: int,
) -> list[int]:
    if k is not None:
        if k <= 0:
            raise ValueError("k must be strictly positive")
        if k > pc_count:
            raise ValueError("k cannot exceed the number of PC cities")
        return [k]
    max_k = min(max_pc_formations, pc_count)
    min_k = max(1, min_possible_formations // 2)
    return list(range(max_k, min_k - 1, -1))


def _build_pc_formation_slots(
    pc_assignments: pd.DataFrame,
    pc_cities: list[CcCity],
    distances: dict[tuple[str, str], float],
    *,
    mvf: int,
) -> tuple[list[dict[str, object]], list[FormationSlot], list[CcCity]]:
    city_by_code = {city.insee_code: city for city in pc_cities}
    assigned_rows = pc_assignments[pc_assignments["assignment_status"] == "assigned"]
    unassigned_rows = pc_assignments[pc_assignments["assignment_status"] == "unassigned"]
    unassigned = [city_by_code[row.insee_code] for row in unassigned_rows.itertuples()]
    rows: list[dict[str, object]] = []
    slots: list[FormationSlot] = []
    cluster_id = 1

    for medoid in sorted(str(value) for value in assigned_rows["medoid_insee"].dropna().unique()):
        member_rows = assigned_rows[assigned_rows["medoid_insee"] == medoid]
        members: list[tuple[CcCity, float]] = []
        for row in member_rows.itertuples():
            city = city_by_code[row.insee_code]
            duration = _duration_between(distances, city.insee_code, medoid)
            members.append((city, duration))
        for slot_index, slot_members in enumerate(_pack_by_cc(members, mvf), start=1):
            pivot = city_by_code[medoid]
            slot = FormationSlot(
                cluster_id=cluster_id,
                pivot=pivot,
                slot_index=slot_index,
                formation_source="PC",
            )
            slots.append(slot)
            for city, duration in slot_members:
                _append_assignment(rows, slot, city, duration, "assigned_pc")
            cluster_id += 1
    return rows, slots, unassigned


def _pack_by_cc(members: list[tuple[CcCity, float]], mvf: int) -> list[list[tuple[CcCity, float]]]:
    bins: list[list[tuple[CcCity, float]]] = []
    bin_cc: list[int] = []
    ordered = sorted(
        members,
        key=lambda item: (
            -item[0].cc_count,
            -(item[1] if isfinite(item[1]) else 0.0),
            item[0].name,
        ),
    )
    for city, duration in ordered:
        best_index: int | None = None
        best_remaining = mvf + 1
        for index, used_cc in enumerate(bin_cc):
            remaining = mvf - used_cc - city.cc_count
            if remaining >= 0 and remaining < best_remaining:
                best_index = index
                best_remaining = remaining
        if best_index is None:
            bins.append([(city, duration)])
            bin_cc.append(city.cc_count)
        else:
            bins[best_index].append((city, duration))
            bin_cc[best_index] += city.cc_count
    return bins


def _fill_pc_slots_with_tpc(
    rows: list[dict[str, object]],
    slots: list[FormationSlot],
    tpc_cities: list[CcCity],
    distances: dict[tuple[str, str], float],
    *,
    mvf: int,
    min_cc: int,
    ttm: float,
) -> set[str]:
    remaining = {city.insee_code: city for city in tpc_cities}
    assigned: set[str] = set()

    for slot in sorted(slots, key=lambda item: (item.cc_total, item.cluster_id)):
        while slot.cc_total < min_cc:
            candidate = _best_tpc_for_slot(slot, remaining.values(), distances, mvf=mvf, ttm=ttm)
            if candidate is None:
                break
            city, duration = candidate
            _append_assignment(rows, slot, city, duration, "assigned_tpc_fill_min")
            assigned.add(city.insee_code)
            remaining.pop(city.insee_code, None)

    candidates: list[tuple[float, str, int]] = []
    for city in remaining.values():
        for slot in slots:
            duration = _duration_between(distances, city.insee_code, slot.pivot.insee_code)
            if isfinite(duration) and duration <= ttm:
                candidates.append((duration, city.insee_code, slot.cluster_id))
    slot_by_id = {slot.cluster_id: slot for slot in slots}
    candidates.sort()
    for duration, code, cluster_id in candidates:
        city = remaining.get(code)
        slot = slot_by_id[cluster_id]
        if city is None or slot.cc_total + city.cc_count > mvf:
            continue
        _append_assignment(rows, slot, city, duration, "assigned_tpc_fill")
        assigned.add(city.insee_code)
        remaining.pop(city.insee_code, None)
    return assigned


def _best_tpc_for_slot(
    slot: FormationSlot,
    candidates: Any,
    distances: dict[tuple[str, str], float],
    *,
    mvf: int,
    ttm: float,
) -> tuple[CcCity, float] | None:
    reachable: list[tuple[float, str, CcCity]] = []
    for city in candidates:
        if slot.cc_total + city.cc_count > mvf:
            continue
        duration = _duration_between(distances, city.insee_code, slot.pivot.insee_code)
        if isfinite(duration) and duration <= ttm:
            reachable.append((duration, city.insee_code, city))
    if not reachable:
        return None
    duration, _, city = min(reachable)
    return city, duration


def _create_tpc_formation_slots(
    rows: list[dict[str, object]],
    slots: list[FormationSlot],
    tpc_cities: list[CcCity],
    distances: dict[tuple[str, str], float],
    *,
    mvf: int,
    min_cc: int,
    ttm: float,
    max_tpc_formations: int,
) -> None:
    remaining = {city.insee_code: city for city in tpc_cities}
    next_cluster_id = max((slot.cluster_id for slot in slots), default=0) + 1
    for _ in range(max_tpc_formations):
        medoid = _best_tpc_pivot(remaining.values(), distances, ttm)
        if medoid is None:
            break
        members = _reachable_tpc_members(medoid, remaining.values(), distances, mvf=mvf, ttm=ttm)
        if sum(city.cc_count for city, _ in members) < min_cc:
            remaining.pop(medoid.insee_code, None)
            continue
        slot = FormationSlot(
            cluster_id=next_cluster_id,
            pivot=medoid,
            slot_index=1,
            formation_source="TPC",
        )
        slots.append(slot)
        for city, duration in members:
            _append_assignment(rows, slot, city, duration, "assigned_tpc_pivot")
            remaining.pop(city.insee_code, None)
        next_cluster_id += 1


def _best_tpc_pivot(
    candidates: Any,
    distances: dict[tuple[str, str], float],
    ttm: float,
) -> CcCity | None:
    best: tuple[int, float, str] | None = None
    best_city: CcCity | None = None
    candidate_list = list(candidates)
    for city in candidate_list:
        reachable = [
            _duration_between(distances, other.insee_code, city.insee_code)
            for other in candidate_list
        ]
        finite = [duration for duration in reachable if isfinite(duration) and duration <= ttm]
        score = (len(finite), -sum(finite), city.insee_code)
        if best is None or score > best:
            best = score
            best_city = city
    return best_city


def _reachable_tpc_members(
    medoid: CcCity,
    candidates: Any,
    distances: dict[tuple[str, str], float],
    *,
    mvf: int,
    ttm: float,
) -> list[tuple[CcCity, float]]:
    reachable: list[tuple[float, str, CcCity]] = []
    for city in candidates:
        duration = _duration_between(distances, city.insee_code, medoid.insee_code)
        if isfinite(duration) and duration <= ttm:
            reachable.append((duration, city.insee_code, city))
    reachable.sort(key=lambda item: (item[0], item[1]))
    members: list[tuple[CcCity, float]] = []
    cc_total = 0
    for duration, _, city in reachable:
        if cc_total + city.cc_count > mvf:
            continue
        members.append((city, duration))
        cc_total += city.cc_count
    return members


def _append_assignment(
    rows: list[dict[str, object]],
    slot: FormationSlot,
    city: CcCity,
    duration: float,
    status: str,
) -> None:
    slot.cc_total += city.cc_count
    slot.member_count += 1
    slot.durations.append(duration)
    rows.append(
        {
            "insee_code": city.insee_code,
            "name": city.name,
            "commune_type": city.commune_type,
            "population": city.population,
            "population_source": city.population_source,
            "cc_count": city.cc_count,
            "lat": city.lat,
            "lon": city.lon,
            "cluster_id": slot.cluster_id,
            "formation_id": slot.formation_id,
            "formation_source": slot.formation_source,
            "slot_index": slot.slot_index,
            "medoid_insee": slot.pivot.insee_code,
            "medoid_name": slot.pivot.name,
            "medoid_type": slot.pivot.commune_type,
            "medoid_lat": slot.pivot.lat,
            "medoid_lon": slot.pivot.lon,
            "duration_to_medoid_min": round(duration, 2) if isfinite(duration) else None,
            "assignment_status": status,
        }
    )


def _summary_from_slots(
    slots: list[FormationSlot],
    assignments: pd.DataFrame,
    *,
    mvf: int,
    min_cc: int,
    ttm: float,
) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for slot in sorted(slots, key=lambda item: item.cluster_id):
        cluster = assignments[assignments["cluster_id"] == slot.cluster_id]
        durations = pd.to_numeric(cluster["duration_to_medoid_min"], errors="coerce")
        rows.append(
            {
                "cluster_id": slot.cluster_id,
                "formation_id": slot.formation_id,
                "formation_source": slot.formation_source,
                "pivot_insee": slot.pivot.insee_code,
                "pivot_name": slot.pivot.name,
                "pivot_type": slot.pivot.commune_type,
                "slot_index": slot.slot_index,
                "size": slot.member_count,
                "cc_total": slot.cc_total,
                "mvf": mvf,
                "min_cc": min_cc,
                "fill_rate": round(slot.cc_total / mvf, 3),
                "avg_duration_to_medoid_min": _round_or_none(durations.mean()),
                "max_duration_to_medoid_min": _round_or_none(durations.max()),
                "ttm": ttm,
                "under_min_cc": slot.cc_total < min_cc,
                "over_capacity": slot.cc_total > mvf,
            }
        )
    return pd.DataFrame(rows)


def _unassigned_df(
    cities: list[CcCity],
    slots: list[FormationSlot],
    distances: dict[tuple[str, str], float],
    ttm: float,
) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for city in sorted(cities, key=lambda item: (item.commune_type, item.name, item.insee_code)):
        best_slot, best_duration = _best_known_slot(city, slots, distances)
        rows.append(
            {
                "insee_code": city.insee_code,
                "name": city.name,
                "commune_type": city.commune_type,
                "population": city.population,
                "population_source": city.population_source,
                "cc_count": city.cc_count,
                "lat": city.lat,
                "lon": city.lon,
                "best_known_pivot_insee": best_slot.pivot.insee_code if best_slot else None,
                "best_known_pivot_name": best_slot.pivot.name if best_slot else None,
                "best_known_duration_min": round(best_duration, 2)
                if isfinite(best_duration)
                else None,
                "ttm": ttm,
                "reason": (
                    "best_over_ttm_or_capacity" if isfinite(best_duration) else "missing_route"
                ),
            }
        )
    return pd.DataFrame(rows, columns=_unassigned_columns())


def _missing_routes_df(
    cities: list[CcCity],
    slots: list[FormationSlot],
    distances: dict[tuple[str, str], float],
) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    seen_pivots = {slot.pivot.insee_code: slot.pivot for slot in slots}
    for city in sorted(cities, key=lambda item: (item.name, item.insee_code)):
        rank = 1
        for pivot in sorted(seen_pivots.values(), key=lambda item: (item.name, item.insee_code)):
            if isfinite(_duration_between(distances, city.insee_code, pivot.insee_code)):
                continue
            rows.append(
                {
                    "origin_insee": city.insee_code,
                    "origin_name": city.name,
                    "origin_type": city.commune_type,
                    "origin_cc_count": city.cc_count,
                    "destination_insee": pivot.insee_code,
                    "destination_name": pivot.name,
                    "destination_type": pivot.commune_type,
                    "missing_route_rank": rank,
                }
            )
            rank += 1
            if rank > 10:
                break
    return pd.DataFrame(rows, columns=_missing_route_columns())


def _best_known_slot(
    city: CcCity,
    slots: list[FormationSlot],
    distances: dict[tuple[str, str], float],
) -> tuple[FormationSlot | None, float]:
    best_slot: FormationSlot | None = None
    best_duration = inf
    for slot in slots:
        duration = _duration_between(distances, city.insee_code, slot.pivot.insee_code)
        if duration < best_duration:
            best_duration = duration
            best_slot = slot
    return best_slot, best_duration


def _cc_score(result: CcOptimizationResult) -> tuple[float, ...]:
    assigned_durations = pd.to_numeric(
        result.assignments["duration_to_medoid_min"],
        errors="coerce",
    )
    summary = result.summary
    under_min_gap = (summary["min_cc"] - summary["cc_total"]).clip(lower=0)
    unassigned_pc = int((result.unassigned["commune_type"] == "PC").sum())
    unassigned_tpc = int((result.unassigned["commune_type"] == "TPC").sum())
    tpc_formations = int((summary["formation_source"] == "TPC").sum())
    max_duration = float(assigned_durations.max()) if not assigned_durations.dropna().empty else inf
    avg_duration = (
        float(assigned_durations.mean()) if not assigned_durations.dropna().empty else inf
    )
    return (
        float(unassigned_pc),
        max_duration,
        avg_duration,
        float((under_min_gap > 0).sum()),
        float(under_min_gap.sum()),
        float(unassigned_tpc),
        float(tpc_formations),
        float(len(summary)),
    )


def _map_assignments(assignments: pd.DataFrame, unassigned: pd.DataFrame) -> pd.DataFrame:
    if unassigned.empty:
        return assignments
    context = unassigned.rename(
        columns={
            "best_known_pivot_insee": "medoid_insee",
            "best_known_pivot_name": "medoid_name",
            "best_known_duration_min": "duration_to_medoid_min",
        }
    ).copy()
    for column in _assignment_columns():
        if column not in context.columns:
            context[column] = None
    context["cluster_id"] = None
    context["assignment_status"] = "unassigned"
    return pd.concat([assignments, context[_assignment_columns()]], ignore_index=True, sort=False)


def _map_summary(summary: pd.DataFrame) -> pd.DataFrame:
    mapped = summary.rename(columns={"pivot_name": "medoid_name"}).copy()
    if "size" not in mapped.columns:
        mapped["size"] = mapped["cc_total"]
    return mapped


def _assignment_columns() -> list[str]:
    return [
        "insee_code",
        "name",
        "commune_type",
        "population",
        "population_source",
        "cc_count",
        "lat",
        "lon",
        "cluster_id",
        "formation_id",
        "formation_source",
        "slot_index",
        "medoid_insee",
        "medoid_name",
        "medoid_type",
        "medoid_lat",
        "medoid_lon",
        "duration_to_medoid_min",
        "assignment_status",
    ]


def _unassigned_columns() -> list[str]:
    return [
        "insee_code",
        "name",
        "commune_type",
        "population",
        "population_source",
        "cc_count",
        "lat",
        "lon",
        "best_known_pivot_insee",
        "best_known_pivot_name",
        "best_known_duration_min",
        "ttm",
        "reason",
    ]


def _missing_route_columns() -> list[str]:
    return [
        "origin_insee",
        "origin_name",
        "origin_type",
        "origin_cc_count",
        "destination_insee",
        "destination_name",
        "destination_type",
        "missing_route_rank",
    ]


def _round_or_none(value: Any) -> float | None:
    if pd.isna(value):
        return None
    return round(float(value), 2)
