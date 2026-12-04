"""Réparation locale stricte d'une solution de l'heuristique gloutonne.

Automatise l'amélioration « manuelle stricte » du 18 juin 2026
(``04_manual_strict/``) : on part du résultat de ``optimize-cc`` et on place
les communes restées non affectées sans jamais dépasser le temps maximal
``ttm`` ni la capacité ``mvf`` d'une formation.

Quatre étapes, dans l'ordre :

1. **insertion directe** dans la formation atteignable (``<= ttm``) la plus
   proche qui a assez de places ;
2. **échange puis insertion** : on libère une place dans une formation
   atteignable en déplaçant un de ses membres vers une autre formation qui a
   de la place et reste à moins de ``ttm`` pour lui (on garde l'échange qui
   ajoute le moins de minutes) ;
3. **nouveau créneau** : s'il reste des communes et que le budget de
   formations le permet, on ouvre une formation au pivot (existant ou non)
   qui en couvre le plus ;
4. **complément des petites formations** : une formation sous ``min_cc`` prend
   des communes proches à des formations qui restent au-dessus de ``min_cc``.

Les communes encore impossibles restent non affectées, et le journal
``actions`` trace chaque mouvement pour relecture.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import inf, isfinite

import pandas as pd

STATUS_REPAIR = "assigned_repair"


@dataclass(frozen=True)
class RepairResult:
    """Résultat de la réparation locale.

    Attributes
    ----------
    assignments : pandas.DataFrame
        Affectations après réparation (même schéma que ``optimize-cc``).
    summary : pandas.DataFrame
        Bilan par formation recalculé.
    unassigned : pandas.DataFrame
        Communes restées non affectées.
    actions : pandas.DataFrame
        Journal : une ligne par mouvement (``insert``, ``swap_then_insert``,
        ``new_slot``, ``fill_under_min``).
    """

    assignments: pd.DataFrame
    summary: pd.DataFrame
    unassigned: pd.DataFrame
    actions: pd.DataFrame


def repair_cc_result(
    assignments: pd.DataFrame,
    unassigned: pd.DataFrame,
    summary: pd.DataFrame,
    distances: dict[tuple[str, str], float],
    *,
    mvf: int,
    ttm: float,
    min_cc: int,
    max_pc_formations: int | None = None,
    max_tpc_formations: int | None = None,
) -> RepairResult:
    """Place les communes non affectées sans violer temps ni capacité.

    Parameters
    ----------
    assignments, unassigned, summary : pandas.DataFrame
        Sorties de ``optimize-cc`` (``*_assignments.csv``,
        ``*_unassigned.csv``, ``*_summary.csv``).
    distances : dict[tuple[str, str], float]
        Temps de trajet en minutes ``(origine, destination)``.
    mvf, ttm, min_cc : int, float, int
        Capacité en CC, temps maximal, remplissage minimal.
    max_pc_formations, max_tpc_formations : int | None
        Budgets de formations pour l'étape 3. ``None`` désactive l'ouverture
        de nouveaux créneaux.

    Returns
    -------
    RepairResult
        Solution réparée et journal des actions.
    """

    state = _State(assignments, summary, distances, mvf=mvf, ttm=ttm)
    pending = unassigned.copy().astype(object)
    pending["insee_code"] = pending["insee_code"].astype(str)
    pending["cc_count"] = pd.to_numeric(pending["cc_count"]).fillna(1).astype(int)
    pending = pending.sort_values(["cc_count", "insee_code"], ascending=[False, True])

    remaining: list[dict] = []
    for city in pending.to_dict("records"):
        if not (state.insert(city) or state.swap_then_insert(city)):
            remaining.append(city)

    if max_pc_formations is not None and max_tpc_formations is not None:
        remaining = state.open_new_slots(remaining, max_pc=max_pc_formations, max_tpc=max_tpc_formations)
    state.fill_under_min(min_cc)

    return RepairResult(
        assignments=state.rows.reset_index(drop=True),
        summary=state.summary(min_cc=min_cc),
        unassigned=pd.DataFrame(remaining, columns=unassigned.columns),
        actions=pd.DataFrame(state.actions, columns=_action_columns()),
    )


class _State:
    """Solution en cours de réparation : affectations, formations, charges."""

    def __init__(
        self,
        assignments: pd.DataFrame,
        summary: pd.DataFrame,
        distances: dict[tuple[str, str], float],
        *,
        mvf: int,
        ttm: float,
    ) -> None:
        self.rows = assignments.copy().astype(object)
        self.rows["insee_code"] = self.rows["insee_code"].astype(str)
        self.rows["formation_id"] = self.rows["formation_id"].astype(str)
        self.rows["cc_count"] = pd.to_numeric(self.rows["cc_count"]).astype(int)
        self.formations = {str(row.formation_id): row._asdict() for row in summary.itertuples(index=False)}
        for formation in self.formations.values():
            formation["pivot_insee"] = str(formation["pivot_insee"])
        self.load = {fid: 0 for fid in self.formations}
        for fid, cc in self.rows.groupby("formation_id")["cc_count"].sum().items():
            self.load[fid] = int(cc)
        self.distances = distances
        self.mvf = mvf
        self.ttm = ttm
        self.actions: list[dict] = []
        self._next_index = 0
        self._names: dict[str, object] = {}

    # -- outils -------------------------------------------------------------
    def duration(self, commune: str, pivot: str) -> float:
        if commune == pivot:
            return 0.0
        return self.distances.get((commune, pivot), inf)

    def to_formation(self, commune: str, fid: str) -> float:
        return self.duration(commune, self.formations[fid]["pivot_insee"])

    def allowed(self, commune_type: object, fid: str) -> bool:
        """C-08 : une commune PC n'entre jamais dans une formation TPC."""

        return not (str(commune_type) == "PC" and str(self.formations[fid].get("formation_source")) == "TPC")

    def free(self, fid: str) -> int:
        return self.mvf - self.load[fid]

    def members(self, fid: str) -> pd.DataFrame:
        return self.rows[self.rows["formation_id"] == fid]

    def place(self, city: dict, fid: str, status: str = STATUS_REPAIR) -> float:
        minutes = self.to_formation(str(city["insee_code"]), fid)
        self._next_index += 1
        self.rows.loc[f"repair-{self._next_index}"] = {
            **{column: city.get(column) for column in self.rows.columns},
            "insee_code": str(city["insee_code"]),
            "cc_count": int(city["cc_count"]),
            **self._formation_fields(fid),
            "duration_to_medoid_min": _round(minutes),
            "assignment_status": status,
        }
        self.load[fid] += int(city["cc_count"])
        return minutes

    def move(self, index: object, fid: str) -> tuple[str, float, float]:
        code = str(self.rows.at[index, "insee_code"])
        cc = int(self.rows.at[index, "cc_count"])
        origin = str(self.rows.at[index, "formation_id"])
        old = self.to_formation(code, origin)
        new = self.to_formation(code, fid)
        for column, value in self._formation_fields(fid).items():
            if column in self.rows.columns:
                self.rows.at[index, column] = value
        self.rows.at[index, "duration_to_medoid_min"] = _round(new)
        self.load[origin] -= cc
        self.load[fid] += cc
        return origin, old, new

    def _formation_fields(self, fid: str) -> dict[str, object]:
        formation = self.formations[fid]
        return {
            "cluster_id": formation.get("cluster_id"),
            "formation_id": fid,
            "formation_source": formation.get("formation_source"),
            "slot_index": formation.get("slot_index"),
            "medoid_insee": formation["pivot_insee"],
            "medoid_name": formation.get("pivot_name"),
            "medoid_type": formation.get("pivot_type"),
        }

    def log(self, kind: str, city: dict | None, fid: str, minutes: float | None, **moved) -> None:
        self.actions.append(
            {
                "action": kind,
                "recovered_insee": city["insee_code"] if city else None,
                "recovered_name": city.get("name") if city else None,
                "insert_into": fid,
                "target_pivot": self.formations[fid].get("pivot_name"),
                "insert_duration_min": _round(minutes),
                **moved,
            }
        )

    # -- étape 1 ------------------------------------------------------------
    def insert(self, city: dict) -> bool:
        code, cc = str(city["insee_code"]), int(city["cc_count"])
        options = sorted(
            (self.to_formation(code, fid), fid)
            for fid in self.formations
            if self.to_formation(code, fid) <= self.ttm
            and self.free(fid) >= cc
            and self.allowed(city.get("commune_type"), fid)
        )
        if not options:
            return False
        fid = options[0][1]
        self.log("insert", city, fid, self.place(city, fid))
        return True

    # -- étape 2 ------------------------------------------------------------
    def swap_then_insert(self, city: dict) -> bool:
        code, cc = str(city["insee_code"]), int(city["cc_count"])
        best: tuple[float, str, object, str] | None = None
        for target in self.formations:
            insert_minutes = self.to_formation(code, target)
            if insert_minutes > self.ttm or not self.allowed(city.get("commune_type"), target):
                continue
            pivot = self.formations[target]["pivot_insee"]
            for index, member in self.members(target).iterrows():
                member_code, member_cc = str(member["insee_code"]), int(member["cc_count"])
                if member_code == pivot or self.free(target) + member_cc < cc:
                    continue
                old = self.to_formation(member_code, target)
                for other in self.formations:
                    if other == target or self.free(other) < member_cc:
                        continue
                    if not self.allowed(member["commune_type"], other):
                        continue
                    new = self.to_formation(member_code, other)
                    if new > self.ttm:
                        continue
                    cost = insert_minutes + new - (old if isfinite(old) else 0.0)
                    if best is None or cost < best[0]:
                        best = (cost, target, index, other)
        if best is None:
            return False
        _, target, index, other = best
        moved_name = self.rows.at[index, "name"]
        moved_code = self.rows.at[index, "insee_code"]
        moved_type = self.rows.at[index, "commune_type"]
        moved_cc = int(self.rows.at[index, "cc_count"])
        free_before = self.free(other)
        origin, old, new = self.move(index, other)
        minutes = self.place(city, target)
        self.log(
            "swap_then_insert",
            city,
            target,
            minutes,
            moved_insee=moved_code,
            moved_name=moved_name,
            moved_type=moved_type,
            moved_cc=moved_cc,
            moved_from=origin,
            moved_from_duration_min=_round(old),
            moved_to=other,
            moved_to_pivot=self.formations[other].get("pivot_name"),
            moved_to_duration_min=_round(new),
            moved_duration_delta_min=_round(new - old),
            moved_to_free_cc_before=free_before,
        )
        return True

    # -- étape 3 ------------------------------------------------------------
    def open_new_slots(self, remaining: list[dict], *, max_pc: int, max_tpc: int) -> list[dict]:
        types = {str(c["insee_code"]): c.get("commune_type") for c in remaining}
        self._names.update({str(c["insee_code"]): c.get("name") for c in remaining})
        types.update({f["pivot_insee"]: f.get("pivot_type") for f in self.formations.values()})
        while remaining:
            used = {"PC": 0, "TPC": 0}
            for formation in self.formations.values():
                used[str(formation.get("formation_source"))] = (
                    used.get(str(formation.get("formation_source")), 0) + 1
                )
            budget = {"PC": max_pc - used.get("PC", 0), "TPC": max_tpc - used.get("TPC", 0)}
            best: tuple[int, float, str, list[dict]] | None = None
            for pivot, pivot_type in types.items():
                if budget.get(str(pivot_type), 0) <= 0:
                    continue
                group, cc_total, minutes = [], 0, 0.0
                for city in sorted(remaining, key=lambda c: self.duration(str(c["insee_code"]), pivot)):
                    d = self.duration(str(city["insee_code"]), pivot)
                    if str(pivot_type) == "TPC" and str(city.get("commune_type")) == "PC":
                        continue
                    if d <= self.ttm and cc_total + int(city["cc_count"]) <= self.mvf:
                        group.append(city)
                        cc_total += int(city["cc_count"])
                        minutes += d
                if group and (best is None or (-cc_total, minutes) < (-best[0], best[1])):
                    best = (cc_total, minutes, pivot, group)
            if best is None:
                break
            _, _, pivot, group = best
            fid = self._new_formation(pivot, str(types[pivot]))
            for city in group:
                self.log("new_slot", city, fid, self.place(city, fid))
            placed = {str(c["insee_code"]) for c in group}
            remaining = [c for c in remaining if str(c["insee_code"]) not in placed]
        return remaining

    def _new_formation(self, pivot: str, pivot_type: str) -> str:
        rank = 1 + sum(1 for f in self.formations.values() if f["pivot_insee"] == pivot)
        fid = f"{pivot}#{rank}"
        model = next((f for f in self.formations.values() if f["pivot_insee"] == pivot), None)
        cluster_ids = [
            int(f["cluster_id"]) for f in self.formations.values() if str(f.get("cluster_id", "")).isdigit()
        ]
        self.formations[fid] = {
            "cluster_id": max(cluster_ids, default=0) + 1,
            "formation_id": fid,
            "formation_source": pivot_type,
            "pivot_insee": pivot,
            "pivot_name": model.get("pivot_name") if model else self._names.get(pivot, pivot),
            "pivot_type": pivot_type,
            "slot_index": rank,
        }
        self.load[fid] = 0
        return fid

    # -- étape 4 ------------------------------------------------------------
    def fill_under_min(self, min_cc: int) -> None:
        for fid in list(self.formations):
            while 0 < self.load[fid] < min_cc:
                best: tuple[float, object] | None = None
                for index, member in self.rows.iterrows():
                    donor = str(member["formation_id"])
                    code, cc = str(member["insee_code"]), int(member["cc_count"])
                    if donor == fid or code == self.formations[donor]["pivot_insee"]:
                        continue
                    if self.load[donor] - cc < min_cc or self.free(fid) < cc:
                        continue
                    if not self.allowed(member["commune_type"], fid):
                        continue
                    d = self.to_formation(code, fid)
                    if d <= self.ttm and (best is None or d < best[0]):
                        best = (d, index)
                if best is None:
                    break
                index = best[1]
                moved = {
                    "moved_insee": self.rows.at[index, "insee_code"],
                    "moved_name": self.rows.at[index, "name"],
                    "moved_type": self.rows.at[index, "commune_type"],
                    "moved_cc": int(self.rows.at[index, "cc_count"]),
                }
                origin, old, new = self.move(index, fid)
                self.log(
                    "fill_under_min",
                    None,
                    fid,
                    None,
                    **moved,
                    moved_from=origin,
                    moved_from_duration_min=_round(old),
                    moved_to=fid,
                    moved_to_pivot=self.formations[fid].get("pivot_name"),
                    moved_to_duration_min=_round(new),
                    moved_duration_delta_min=_round(new - old),
                )

    # -- bilan --------------------------------------------------------------
    def summary(self, *, min_cc: int) -> pd.DataFrame:
        records = []
        for fid, formation in self.formations.items():
            members = self.members(fid)
            durations = pd.to_numeric(members["duration_to_medoid_min"], errors="coerce")
            cc_total = self.load[fid]
            records.append(
                {
                    "cluster_id": formation.get("cluster_id"),
                    "formation_id": fid,
                    "formation_source": formation.get("formation_source"),
                    "pivot_insee": formation["pivot_insee"],
                    "pivot_name": formation.get("pivot_name"),
                    "pivot_type": formation.get("pivot_type"),
                    "slot_index": formation.get("slot_index"),
                    "size": len(members),
                    "cc_total": cc_total,
                    "mvf": self.mvf,
                    "min_cc": min_cc,
                    "free_cc": self.mvf - cc_total,
                    "fill_rate": round(cc_total / self.mvf, 3),
                    "avg_duration_to_medoid_min": _round(durations.mean()),
                    "max_duration_to_medoid_min": _round(durations.max()),
                    "ttm": self.ttm,
                    "under_min_cc": cc_total < min_cc,
                    "over_capacity": cc_total > self.mvf,
                }
            )
        return pd.DataFrame(records)


def _action_columns() -> list[str]:
    return [
        "action",
        "recovered_insee",
        "recovered_name",
        "insert_into",
        "target_pivot",
        "insert_duration_min",
        "moved_insee",
        "moved_name",
        "moved_type",
        "moved_cc",
        "moved_from",
        "moved_from_duration_min",
        "moved_to",
        "moved_to_pivot",
        "moved_to_duration_min",
        "moved_duration_delta_min",
        "moved_to_free_cc_before",
    ]


def _round(value: float | None) -> float | None:
    if value is None or pd.isna(value) or not isfinite(float(value)):
        return None
    return round(float(value), 2)
