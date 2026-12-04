from __future__ import annotations

import random
import sqlite3
from math import inf, isfinite
from pathlib import Path
from typing import Any

import pandas as pd

from travel_times.io_ods import write_ods
from travel_times.sandbox_cc_optimization import (
    CcCity,
    CcOptimizationResult,
    FormationSlot,
    _append_assignment,
    _assignment_columns,
    _fetch_cc_cities,
    _fetch_route_minutes,
    _missing_routes_df,
    _round_or_none,
    _summary_from_slots,
    _threshold_label,
    _unassigned_columns,
)
from travel_times.sandbox_clustering import (
    ClusterCity,
    _distance as _duration_between,
    cluster_map_html,
)


def run_cc_optimization_version22juin_from_db(
    conn: sqlite3.Connection,
    *,
    population_path: Path | None = None,
    population_sheet_name: str | int | None = None,
    mvf: int = 12,
    ttm: float = 60.0,
    min_cc: int = 6,
    min_pivot_population: int = 1500,
    max_pc_formations: int = 50,
    k: int | None = None,
    max_iter: int = 30,
    seed: int = 42,
    symmetrize: bool = False,
    missing_penalty_multiplier: float = 10.0,
) -> CcOptimizationResult:
    """Version 22 juin: PC pivots constrained, then TPC grouping/fill step."""
    if mvf <= 0:
        raise ValueError("mvf must be strictly positive")
    if ttm <= 0:
        raise ValueError("ttm must be strictly positive")
    if min_cc <= 0:
        raise ValueError("min_cc must be strictly positive")
    if min_cc > mvf:
        raise ValueError("min_cc cannot exceed mvf")
    if min_pivot_population < 0:
        raise ValueError("min_pivot_population cannot be negative")
    if max_pc_formations <= 0:
        raise ValueError("max_pc_formations must be strictly positive")

    cities = _fetch_cc_cities(conn, population_path, population_sheet_name)
    pc_cities = [city for city in cities if city.commune_type == "PC"]
    tpc_cities = [city for city in cities if city.commune_type == "TPC"]
    pivot_codes = {
        city.insee_code
        for city in pc_cities
        if city.population is not None and city.population > min_pivot_population
    }
    if not pc_cities:
        raise ValueError("No PC city available for Version22juin optimization")
    if not pivot_codes:
        raise ValueError(
            "No PC city with population greater than "
            f"{min_pivot_population} available as pivot"
        )

    all_distances = _fetch_route_minutes(conn, max_minutes=None, symmetrize=symmetrize)
    threshold_distances = _fetch_route_minutes(conn, max_minutes=ttm, symmetrize=symmetrize)
    k_values = _restricted_k_values(k, max_pc_formations, len(pivot_codes))

    best_result: CcOptimizationResult | None = None
    best_score: tuple[float, ...] | None = None
    for index, cluster_count in enumerate(k_values):
        pc_result = _restricted_kmedoids_travel_times(
            [_cluster_city(city) for city in pc_cities],
            threshold_distances,
            eligible_medoids=pivot_codes,
            k=cluster_count,
            max_iter=max_iter,
            seed=seed + index,
            missing_penalty_multiplier=missing_penalty_multiplier,
        )
        assignment_rows, slots, pc_unassigned = _build_pc_slots_min_cc(
            pc_result.assignments,
            pc_cities,
            threshold_distances,
            mvf=mvf,
            min_cc=min_cc,
        )
        if len(slots) > max_pc_formations:
            continue
        if not slots:
            continue
        pc_unassigned = _recover_unassigned_pc_into_slots(
            assignment_rows,
            slots,
            pc_unassigned,
            all_distances,
            mvf=mvf,
            ttm=ttm,
        )
        _improve_assignments_with_pair_swaps(
            assignment_rows,
            slots,
            all_distances,
            mvf=mvf,
            ttm=ttm,
        )
        tpc_unassigned = _create_tpc_slots_then_fill_pc_slots(
            assignment_rows,
            slots,
            tpc_cities,
            all_distances,
            mvf=mvf,
            min_cc=min_cc,
            ttm=ttm,
        )

        assignments = pd.DataFrame(assignment_rows, columns=_assignment_columns())
        summary = _summary_from_slots(slots, assignments, mvf=mvf, min_cc=min_cc, ttm=ttm)
        assigned_codes = set(assignments["insee_code"]) if not assignments.empty else set()
        unassigned_cities = [
            city for city in [*pc_unassigned, *tpc_unassigned] if city.insee_code not in assigned_codes
        ]
        unassigned = _version22juin_unassigned_df(unassigned_cities, slots, all_distances, ttm)
        missing_routes = _missing_routes_df(unassigned_cities, slots, all_distances)
        result = CcOptimizationResult(
            assignments=assignments,
            summary=summary,
            unassigned=unassigned,
            missing_routes=missing_routes,
            tested_k=cluster_count,
            iterations=pc_result.iterations,
        )
        score = _version22juin_score(result)
        if best_score is None or score < best_score:
            best_score = score
            best_result = result

    if best_result is None:
        raise ValueError("No Version22juin optimization candidate could be built")
    return best_result


def export_cc_optimization_version22juin_result(
    result: CcOptimizationResult,
    output_dir: Path,
    *,
    mvf: int,
    ttm: float,
    min_cc: int,
    min_pivot_population: int,
    max_pc_formations: int,
) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    ttm_label = _threshold_label(ttm)
    prefix = (
        f"version22juin_ttm{ttm_label}min_mvf{mvf}_mincc{min_cc}"
        f"_pivotpopgt{min_pivot_population}"
    )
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
            title="Optimisation CC Version22juin",
            description=(
                "Pivots PC de population > "
                f"{min_pivot_population}, groupes TPC ajoutes avec pivots TPC "
                "les plus peuples possibles, TPC restantes vers PC non pleines, "
                f"groupes PC d'au moins {min_cc} CC, mvf={mvf}, "
                f"maximum {max_pc_formations} formations PC."
            ),
        ),
        encoding="utf-8",
    )
    return paths


class _RestrictedClusterResult:
    def __init__(
        self,
        *,
        assignments: pd.DataFrame,
        medoids: list[str],
        iterations: int,
    ) -> None:
        self.assignments = assignments
        self.medoids = medoids
        self.iterations = iterations


def _restricted_k_values(k: int | None, max_pc_formations: int, pivot_count: int) -> list[int]:
    if k is not None:
        if k <= 0:
            raise ValueError("k must be strictly positive")
        if k > pivot_count:
            raise ValueError("k cannot exceed the number of eligible pivot cities")
        return [k]
    return list(range(min(max_pc_formations, pivot_count), 0, -1))


def _restricted_kmedoids_travel_times(
    cities: list[ClusterCity],
    distances: dict[tuple[str, str], float],
    *,
    eligible_medoids: set[str],
    k: int,
    max_iter: int,
    seed: int,
    missing_penalty_multiplier: float,
) -> _RestrictedClusterResult:
    codes = [city.insee_code for city in cities]
    city_by_code = {city.insee_code: city for city in cities}
    eligible_codes = [code for code in codes if code in eligible_medoids]
    finite_values = [value for value in distances.values() if isfinite(value)]
    max_finite = max(finite_values, default=1.0)
    missing_penalty = max_finite * missing_penalty_multiplier

    medoids = _initial_restricted_medoids(codes, eligible_codes, distances, k, seed)
    assignments: dict[str, str | None] = {}
    iterations = 0
    for iteration in range(1, max_iter + 1):
        iterations = iteration
        assignments = _assign_to_restricted_medoids(codes, medoids, distances)
        new_medoids = _update_restricted_medoids(
            codes,
            assignments,
            medoids,
            eligible_medoids,
            distances,
            missing_penalty,
        )
        if new_medoids == medoids:
            break
        medoids = new_medoids

    assignments = _assign_to_restricted_medoids(codes, medoids, distances)
    assignment_rows: list[dict[str, object]] = []
    cluster_ids = {medoid: index + 1 for index, medoid in enumerate(medoids)}
    for code in codes:
        city = city_by_code[code]
        medoid = assignments[code]
        duration = _duration_between(distances, code, medoid) if medoid else inf
        medoid_city = city_by_code.get(medoid) if medoid else None
        assignment_rows.append(
            {
                "insee_code": city.insee_code,
                "name": city.name,
                "commune_type": city.commune_type,
                "lat": city.lat,
                "lon": city.lon,
                "cluster_id": cluster_ids.get(medoid),
                "medoid_insee": medoid,
                "medoid_name": medoid_city.name if medoid_city else None,
                "medoid_lat": medoid_city.lat if medoid_city else None,
                "medoid_lon": medoid_city.lon if medoid_city else None,
                "duration_to_medoid_min": round(duration, 2) if isfinite(duration) else None,
                "assignment_status": "assigned" if medoid else "unassigned",
            }
        )
    return _RestrictedClusterResult(
        assignments=pd.DataFrame(assignment_rows),
        medoids=medoids,
        iterations=iterations,
    )


def _initial_restricted_medoids(
    codes: list[str],
    eligible_codes: list[str],
    distances: dict[tuple[str, str], float],
    k: int,
    seed: int,
) -> list[str]:
    rng = random.Random(seed)
    ordered = eligible_codes.copy()
    rng.shuffle(ordered)
    coverage = {
        code: sum(1 for other in codes if isfinite(_duration_between(distances, other, code)))
        for code in eligible_codes
    }
    first = max(ordered, key=lambda code: (coverage[code], code))
    medoids = [first]
    while len(medoids) < k:
        candidates = [code for code in ordered if code not in medoids]
        next_medoid = max(
            candidates,
            key=lambda code: _nearest_finite_distance(code, medoids, distances),
        )
        medoids.append(next_medoid)
    return sorted(medoids)


def _assign_to_restricted_medoids(
    codes: list[str],
    medoids: list[str],
    distances: dict[tuple[str, str], float],
) -> dict[str, str | None]:
    assignments: dict[str, str | None] = {}
    for code in codes:
        nearest = min(medoids, key=lambda medoid: (_duration_between(distances, code, medoid), medoid))
        if isfinite(_duration_between(distances, code, nearest)):
            assignments[code] = nearest
        else:
            assignments[code] = None
    return assignments


def _update_restricted_medoids(
    codes: list[str],
    assignments: dict[str, str | None],
    medoids: list[str],
    eligible_medoids: set[str],
    distances: dict[tuple[str, str], float],
    missing_penalty: float,
) -> list[str]:
    new_medoids: list[str] = []
    for medoid in medoids:
        members = [code for code in codes if assignments.get(code) == medoid]
        eligible_members = [code for code in members if code in eligible_medoids]
        if not eligible_members:
            new_medoids.append(medoid)
            continue
        best_member = min(
            eligible_members,
            key=lambda candidate: (
                _cluster_cost(candidate, members, distances, missing_penalty),
                candidate,
            ),
        )
        new_medoids.append(best_member)
    return sorted(new_medoids)


def _nearest_finite_distance(
    code: str,
    medoids: list[str],
    distances: dict[tuple[str, str], float],
) -> float:
    nearest = min(_duration_between(distances, code, medoid) for medoid in medoids)
    return nearest if isfinite(nearest) else inf


def _cluster_cost(
    candidate: str,
    members: list[str],
    distances: dict[tuple[str, str], float],
    missing_penalty: float,
) -> float:
    total = 0.0
    for member in members:
        value = _duration_between(distances, member, candidate)
        total += value if isfinite(value) else missing_penalty
    return total


def _cluster_city(city: CcCity) -> ClusterCity:
    return ClusterCity(
        insee_code=city.insee_code,
        name=city.name,
        commune_type=city.commune_type,
        lat=city.lat,
        lon=city.lon,
    )


def _build_pc_slots_min_cc(
    pc_assignments: pd.DataFrame,
    pc_cities: list[CcCity],
    distances: dict[tuple[str, str], float],
    *,
    mvf: int,
    min_cc: int,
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
        for slot_index, slot_members in enumerate(
            _pack_by_cc(members, mvf, preferred_code=medoid),
            start=1,
        ):
            cc_total = sum(city.cc_count for city, _ in slot_members)
            if cc_total < min_cc:
                unassigned.extend(city for city, _ in slot_members)
                continue
            pivot = city_by_code[medoid]
            slot = FormationSlot(
                cluster_id=cluster_id,
                pivot=pivot,
                slot_index=slot_index,
                formation_source="PC_VERSION22JUIN",
            )
            slots.append(slot)
            for city, duration in slot_members:
                _append_assignment(rows, slot, city, duration, "assigned_pc_version22juin")
            cluster_id += 1
    return rows, slots, unassigned


def _recover_unassigned_pc_into_slots(
    rows: list[dict[str, object]],
    slots: list[FormationSlot],
    pc_unassigned: list[CcCity],
    distances: dict[tuple[str, str], float],
    *,
    mvf: int,
    ttm: float,
) -> list[CcCity]:
    remaining = {city.insee_code: city for city in pc_unassigned}
    ordered = sorted(
        remaining.values(),
        key=lambda city: (
            _feasible_slot_count(city, slots, distances, mvf=mvf, ttm=ttm),
            _nearest_feasible_slot_duration(city, slots, distances, mvf=mvf, ttm=ttm),
            city.name,
            city.insee_code,
        ),
    )
    for city in ordered:
        if city.insee_code not in remaining:
            continue
        feasible = _feasible_slots(city, slots, distances, mvf=mvf, ttm=ttm)
        if not feasible:
            continue
        duration, _, slot = min(feasible, key=lambda item: (item[0], item[1]))
        _append_assignment(
            rows,
            slot,
            city,
            duration,
            "assigned_pc_version22juin_recovered",
        )
        remaining.pop(city.insee_code, None)
    return list(remaining.values())


def _create_tpc_slots_then_fill_pc_slots(
    rows: list[dict[str, object]],
    slots: list[FormationSlot],
    tpc_cities: list[CcCity],
    distances: dict[tuple[str, str], float],
    *,
    mvf: int,
    min_cc: int,
    ttm: float,
) -> list[CcCity]:
    remaining = {city.insee_code: city for city in tpc_cities}
    next_cluster_id = max((slot.cluster_id for slot in slots), default=0) + 1

    while True:
        pivot_and_members = _best_tpc_pivot_and_members(
            remaining.values(),
            distances,
            mvf=mvf,
            min_cc=min_cc,
            ttm=ttm,
        )
        if pivot_and_members is None:
            break
        pivot, members = pivot_and_members
        slot = FormationSlot(
            cluster_id=next_cluster_id,
            pivot=pivot,
            slot_index=1,
            formation_source="TPC_VERSION22JUIN",
        )
        slots.append(slot)
        for city, duration in members:
            _append_assignment(rows, slot, city, duration, "assigned_tpc_version22juin")
            remaining.pop(city.insee_code, None)
        next_cluster_id += 1

    assigned_to_pc = _fill_remaining_tpc_into_pc_slots(
        rows,
        slots,
        remaining.values(),
        distances,
        mvf=mvf,
        ttm=ttm,
    )
    for code in assigned_to_pc:
        remaining.pop(code, None)
    return list(remaining.values())


def _best_tpc_pivot_and_members(
    candidates: Any,
    distances: dict[tuple[str, str], float],
    *,
    mvf: int,
    min_cc: int,
    ttm: float,
) -> tuple[CcCity, list[tuple[CcCity, float]]] | None:
    best: tuple[int, int, int, float, str] | None = None
    best_pivot: CcCity | None = None
    best_members: list[tuple[CcCity, float]] = []
    candidate_list = list(candidates)
    for pivot in candidate_list:
        members = _reachable_members_for_pivot(
            pivot,
            candidate_list,
            distances,
            mvf=mvf,
            ttm=ttm,
        )
        cc_total = sum(city.cc_count for city, _ in members)
        if cc_total < min_cc:
            continue
        max_duration = max((duration for _, duration in members), default=0.0)
        score = (
            pivot.population if pivot.population is not None else -1,
            pivot.cc_count,
            cc_total,
            -max_duration,
            pivot.insee_code,
        )
        if best is None or score > best:
            best = score
            best_pivot = pivot
            best_members = members
    if best_pivot is None:
        return None
    return best_pivot, best_members


def _reachable_members_for_pivot(
    pivot: CcCity,
    candidates: list[CcCity],
    distances: dict[tuple[str, str], float],
    *,
    mvf: int,
    ttm: float,
) -> list[tuple[CcCity, float]]:
    reachable: list[tuple[float, int, str, CcCity]] = []
    for city in candidates:
        duration = _duration_between(distances, city.insee_code, pivot.insee_code)
        if isfinite(duration) and duration <= ttm:
            pivot_priority = 0 if city.insee_code == pivot.insee_code else 1
            reachable.append((duration, pivot_priority, city.insee_code, city))
    reachable.sort(key=lambda item: (item[1], item[0], item[2]))

    members: list[tuple[CcCity, float]] = []
    cc_total = 0
    for duration, _, _, city in reachable:
        if cc_total + city.cc_count > mvf:
            continue
        members.append((city, duration))
        cc_total += city.cc_count
    return members


def _fill_remaining_tpc_into_pc_slots(
    rows: list[dict[str, object]],
    slots: list[FormationSlot],
    tpc_cities: Any,
    distances: dict[tuple[str, str], float],
    *,
    mvf: int,
    ttm: float,
) -> set[str]:
    remaining = {city.insee_code: city for city in tpc_cities}
    pc_slots = [slot for slot in slots if slot.formation_source == "PC_VERSION22JUIN"]
    candidates: list[tuple[float, str, int]] = []
    for city in remaining.values():
        for slot in pc_slots:
            duration = _duration_between(distances, city.insee_code, slot.pivot.insee_code)
            if isfinite(duration) and duration <= ttm:
                candidates.append((duration, city.insee_code, slot.cluster_id))
    candidates.sort()

    assigned: set[str] = set()
    slot_by_id = {slot.cluster_id: slot for slot in pc_slots}
    for duration, code, cluster_id in candidates:
        city = remaining.get(code)
        slot = slot_by_id[cluster_id]
        if city is None or slot.cc_total + city.cc_count > mvf:
            continue
        _append_assignment(rows, slot, city, duration, "assigned_tpc_version22juin_pc_fill")
        assigned.add(code)
        remaining.pop(code, None)
    return assigned


def _feasible_slot_count(
    city: CcCity,
    slots: list[FormationSlot],
    distances: dict[tuple[str, str], float],
    *,
    mvf: int,
    ttm: float,
) -> int:
    return len(_feasible_slots(city, slots, distances, mvf=mvf, ttm=ttm))


def _nearest_feasible_slot_duration(
    city: CcCity,
    slots: list[FormationSlot],
    distances: dict[tuple[str, str], float],
    *,
    mvf: int,
    ttm: float,
) -> float:
    feasible = _feasible_slots(city, slots, distances, mvf=mvf, ttm=ttm)
    if not feasible:
        return inf
    return min(duration for duration, _, _ in feasible)


def _feasible_slots(
    city: CcCity,
    slots: list[FormationSlot],
    distances: dict[tuple[str, str], float],
    *,
    mvf: int,
    ttm: float,
) -> list[tuple[float, int, FormationSlot]]:
    feasible: list[tuple[float, int, FormationSlot]] = []
    for slot in slots:
        if slot.cc_total + city.cc_count > mvf:
            continue
        duration = _duration_between(distances, city.insee_code, slot.pivot.insee_code)
        if isfinite(duration) and duration <= ttm:
            feasible.append((duration, slot.cluster_id, slot))
    return feasible


def _improve_assignments_with_pair_swaps(
    rows: list[dict[str, object]],
    slots: list[FormationSlot],
    distances: dict[tuple[str, str], float],
    *,
    mvf: int,
    ttm: float,
) -> None:
    slot_by_id = {slot.cluster_id: slot for slot in slots}
    max_swaps = max(1, len(rows) * len(rows))
    performed_swaps = 0
    epsilon = 1e-9
    while performed_swaps < max_swaps:
        best: tuple[tuple[float, float, float, str, str], int, int, float, float] | None = None
        for left_index, left in enumerate(rows):
            left_slot = slot_by_id[int(left["cluster_id"])]
            left_code = str(left["insee_code"])
            if left_code == left_slot.pivot.insee_code:
                continue
            for right_index in range(left_index + 1, len(rows)):
                right = rows[right_index]
                right_slot = slot_by_id[int(right["cluster_id"])]
                if left_slot.cluster_id == right_slot.cluster_id:
                    continue
                right_code = str(right["insee_code"])
                if right_code == right_slot.pivot.insee_code:
                    continue

                left_cc = int(left["cc_count"])
                right_cc = int(right["cc_count"])
                if left_slot.cc_total - left_cc + right_cc > mvf:
                    continue
                if right_slot.cc_total - right_cc + left_cc > mvf:
                    continue

                left_new_duration = _duration_between(
                    distances,
                    left_code,
                    right_slot.pivot.insee_code,
                )
                right_new_duration = _duration_between(
                    distances,
                    right_code,
                    left_slot.pivot.insee_code,
                )
                if not (
                    isfinite(left_new_duration)
                    and isfinite(right_new_duration)
                    and left_new_duration <= ttm
                    and right_new_duration <= ttm
                ):
                    continue

                left_old_duration = _current_row_duration(left, left_slot, distances)
                right_old_duration = _current_row_duration(right, right_slot, distances)
                if not (isfinite(left_old_duration) and isfinite(right_old_duration)):
                    continue
                old_max = max(left_old_duration, right_old_duration)
                new_max = max(left_new_duration, right_new_duration)
                old_sum = left_old_duration + right_old_duration
                new_sum = left_new_duration + right_new_duration
                if new_sum >= old_sum - epsilon:
                    continue
                if new_max > old_max + epsilon:
                    continue

                candidate = (
                    old_max - new_max,
                    old_sum - new_sum,
                    -new_max,
                    left_code,
                    right_code,
                )
                if best is None or candidate > best[0]:
                    best = (
                        candidate,
                        left_index,
                        right_index,
                        left_new_duration,
                        right_new_duration,
                    )

        if best is None:
            break
        _, left_index, right_index, left_new_duration, right_new_duration = best
        _swap_assignment_rows(
            rows[left_index],
            rows[right_index],
            slot_by_id,
            left_new_duration,
            right_new_duration,
        )
        performed_swaps += 1


def _current_row_duration(
    row: dict[str, object],
    slot: FormationSlot,
    distances: dict[tuple[str, str], float],
) -> float:
    return _duration_between(
        distances,
        str(row["insee_code"]),
        slot.pivot.insee_code,
    )


def _swap_assignment_rows(
    left: dict[str, object],
    right: dict[str, object],
    slot_by_id: dict[int, FormationSlot],
    left_new_duration: float,
    right_new_duration: float,
) -> None:
    left_slot = slot_by_id[int(left["cluster_id"])]
    right_slot = slot_by_id[int(right["cluster_id"])]
    left_cc = int(left["cc_count"])
    right_cc = int(right["cc_count"])

    left_slot.cc_total = left_slot.cc_total - left_cc + right_cc
    right_slot.cc_total = right_slot.cc_total - right_cc + left_cc
    _move_row_to_slot(left, right_slot, left_new_duration, "assigned_pc_version22juin_swapped")
    _move_row_to_slot(right, left_slot, right_new_duration, "assigned_pc_version22juin_swapped")


def _move_row_to_slot(
    row: dict[str, object],
    slot: FormationSlot,
    duration: float,
    status: str,
) -> None:
    row["cluster_id"] = slot.cluster_id
    row["formation_id"] = slot.formation_id
    row["formation_source"] = slot.formation_source
    row["slot_index"] = slot.slot_index
    row["medoid_insee"] = slot.pivot.insee_code
    row["medoid_name"] = slot.pivot.name
    row["medoid_type"] = slot.pivot.commune_type
    row["medoid_lat"] = slot.pivot.lat
    row["medoid_lon"] = slot.pivot.lon
    row["duration_to_medoid_min"] = round(duration, 2)
    row["assignment_status"] = status


def _pack_by_cc(
    members: list[tuple[CcCity, float]],
    mvf: int,
    *,
    preferred_code: str | None = None,
) -> list[list[tuple[CcCity, float]]]:
    bins: list[list[tuple[CcCity, float]]] = []
    bin_cc: list[int] = []
    preferred = [item for item in members if item[0].insee_code == preferred_code]
    others = [item for item in members if item[0].insee_code != preferred_code]
    ordered = [
        *preferred,
        *sorted(
            others,
            key=lambda item: (
                -item[0].cc_count,
                -(item[1] if isfinite(item[1]) else 0.0),
                item[0].name,
            ),
        ),
    ]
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


def _version22juin_unassigned_df(
    cities: list[CcCity],
    slots: list[FormationSlot],
    distances: dict[tuple[str, str], float],
    ttm: float,
) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for city in sorted(cities, key=lambda item: (item.commune_type, item.name, item.insee_code)):
        best_slot, best_duration = _best_known_slot(city, slots, distances)
        if city.commune_type == "TPC":
            reason = "tpc_no_valid_group_or_pc_capacity_version22juin"
        elif isfinite(best_duration):
            reason = "pc_no_valid_group_mincc_or_capacity"
        else:
            reason = "missing_route_to_allowed_pivot"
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
                "reason": reason,
            }
        )
    return pd.DataFrame(rows, columns=_unassigned_columns())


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


def _version22juin_score(result: CcOptimizationResult) -> tuple[float, ...]:
    assigned_durations = pd.to_numeric(
        result.assignments["duration_to_medoid_min"],
        errors="coerce",
    )
    unassigned_pc = int((result.unassigned["commune_type"] == "PC").sum())
    unassigned_tpc = int((result.unassigned["commune_type"] == "TPC").sum())
    tpc_formations = int((result.summary["formation_source"] == "TPC_VERSION22JUIN").sum())
    max_duration = float(assigned_durations.max()) if not assigned_durations.dropna().empty else inf
    avg_duration = (
        float(assigned_durations.mean()) if not assigned_durations.dropna().empty else inf
    )
    return (
        float(unassigned_pc),
        max_duration,
        avg_duration,
        float(unassigned_tpc),
        float(tpc_formations),
        float(len(result.summary)),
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
    context["assignment_status"] = "unassigned"
    return pd.concat([assignments, context[_assignment_columns()]], ignore_index=True, sort=False)


def _map_summary(summary: pd.DataFrame) -> pd.DataFrame:
    mapped = summary.rename(columns={"pivot_name": "medoid_name"}).copy()
    if "max_duration_to_medoid_min" not in mapped.columns:
        mapped["max_duration_to_medoid_min"] = None
    mapped["max_duration_to_medoid_min"] = mapped["max_duration_to_medoid_min"].map(
        _round_or_none
    )
    return mapped
