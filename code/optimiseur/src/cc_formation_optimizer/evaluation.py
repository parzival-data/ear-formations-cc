"""Évaluation commune de n'importe quelle solution d'affectation.

Toutes les méthodes du projet (CP-SAT, heuristique gloutonne, réparation
locale, k-medoids, solution manuelle…) produisent un CSV « une ligne par
commune ». Ce module les lit tous, les mesure avec **la même règle** que le
modèle CP-SAT (temps de trajet, capacité, remplissage, budgets, slots par
pivot, compatibilités, type de session, objectif pondéré) et produit un bilan
comparable.

Comme dans le modèle, un trajet absent de la matrice est **interdit**
(décision D-008, ``a_ij = 0``) : le temps écrit dans le fichier
sert seulement aux indicateurs, jamais à rendre la solution réalisable.
Libellés des contrôles : identifiants de ``02-modele/contraintes.md``.

Formats reconnus automatiquement :

- sorties CP-SAT (``communes_affectees.csv``) : ``code_commune``,
  ``id_session``, ``code_pivot``, ``type_session``, ``temps_trajet_minutes`` ;
- sorties des heuristiques (``*_assignments.csv``) : ``insee_code``,
  ``formation_id`` ou ``cluster_id``, ``medoid_insee``,
  ``duration_to_medoid_min``, ``assignment_status``.

Le type d'une session est lu dans le fichier s'il y figure, sinon déduit du
pivot (pivot TPC → session TPC), comme dans le bac à sable.
"""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from cc_formation_optimizer.config import OptimizerConfig
from cc_formation_optimizer.domain import Commune, Compatibility, TravelTime
from cc_formation_optimizer.parameters import (
    cc_count_for_population,
    eligibility_costs_for_population,
    slots_for_commune,
)


class EvaluationError(ValueError):
    """Fichier de solution illisible ou incohérent avec les données."""


@dataclass(frozen=True)
class AssignmentRow:
    """Affectation normalisée d'une commune.

    Attributes
    ----------
    commune_id : str
        Code de la commune.
    session_id : str | None
        Identifiant de la session, ``None`` si la commune n'est pas affectée.
    pivot_id : str | None
        Code du pivot de la session.
    session_type : str | None
        ``PC`` ou ``TPC`` si le fichier le précise.
    file_minutes : float | None
        Temps de trajet écrit dans le fichier. Utilisé seulement pour les
        indicateurs quand la matrice ne connaît pas le couple : le trajet
        reste alors une violation (D-008).
    """

    commune_id: str
    session_id: str | None
    pivot_id: str | None
    session_type: str | None = None
    file_minutes: float | None = None


@dataclass
class EvaluationResult:
    """Bilan d'une solution, mesuré avec les règles du modèle."""

    name: str
    source: str
    indicators: dict[str, Any] = field(default_factory=dict)
    violations: dict[str, int] = field(default_factory=dict)
    objective: dict[str, Any] = field(default_factory=dict)
    details: dict[str, list[str]] = field(default_factory=dict)
    parameters_used: dict[str, Any] = field(default_factory=dict)

    @property
    def is_feasible(self) -> bool:
        """Vrai si aucune contrainte du modèle n'est violée."""

        return all(count == 0 for count in self.violations.values())

    def to_dict(self) -> dict[str, Any]:
        """Sérialise le bilan (JSON)."""

        data = asdict(self)
        data["is_feasible"] = self.is_feasible
        return data


_CP_SAT_COLUMNS = ("code_commune", "id_session", "code_pivot")
_HEURISTIC_COLUMNS = ("insee_code", "medoid_insee")


def read_assignments(path: Path) -> list[AssignmentRow]:
    """Lit un CSV de solution (CP-SAT ou heuristique) et le normalise.

    Parameters
    ----------
    path : Path
        Fichier CSV, une ligne par commune.

    Returns
    -------
    list[AssignmentRow]
        Affectations normalisées.

    Raises
    ------
    EvaluationError
        Si le format n'est pas reconnu.
    """

    if not path.exists():
        raise EvaluationError(f"Fichier introuvable : {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        columns = set(reader.fieldnames or [])
        rows = list(reader)

    if set(_CP_SAT_COLUMNS) <= columns:
        return [
            AssignmentRow(
                commune_id=_code(row["code_commune"]),
                session_id=_text(row.get("id_session")),
                pivot_id=_code(row.get("code_pivot")) or None,
                session_type=_text(row.get("type_session")),
                file_minutes=_float(row.get("temps_trajet_minutes")),
            )
            for row in rows
        ]
    if set(_HEURISTIC_COLUMNS) <= columns:
        session_column = "formation_id" if "formation_id" in columns else "cluster_id"
        result = []
        for row in rows:
            status = (row.get("assignment_status") or "").lower()
            assigned = bool(_text(row.get(session_column))) and not status.startswith("unassigned")
            result.append(
                AssignmentRow(
                    commune_id=_code(row["insee_code"]),
                    session_id=_text(row.get(session_column)) if assigned else None,
                    pivot_id=_code(row.get("medoid_insee")) if assigned else None,
                    file_minutes=_float(row.get("duration_to_medoid_min")),
                )
            )
        return result
    raise EvaluationError(
        f"Format non reconnu pour {path.name} : colonnes attendues {_CP_SAT_COLUMNS} "
        f"(CP-SAT) ou {_HEURISTIC_COLUMNS} (heuristiques)."
    )


def evaluate_solution(
    name: str,
    assignments: list[AssignmentRow],
    communes: list[Commune],
    travel_times: list[TravelTime],
    config: OptimizerConfig,
    source: str = "",
    compatibilities: list[Compatibility] | None = None,
) -> EvaluationResult:
    """Mesure une solution avec les contraintes et l'objectif du modèle.

    Parameters
    ----------
    name : str
        Nom de la méthode, pour les tableaux.
    assignments : list[AssignmentRow]
        Solution normalisée (``read_assignments``).
    communes, travel_times : list
        Données préparées (``prepare-data``).
    config : OptimizerConfig
        Paramètres T, Q, L, budgets et poids.
    source : str
        Chemin du fichier évalué, recopié dans le bilan.
    compatibilities : list[Compatibility] | None
        Compatibilités métier ``b_ij`` (absentes = autorisées, comme dans
        le modèle).

    Returns
    -------
    EvaluationResult
        Indicateurs, violations par contrainte et objectif recalculé.
    """

    params = config.parameters
    by_id = {commune.commune_id: commune for commune in communes}
    tau = {(t.origin_id, t.destination_id): t.minutes for t in travel_times}
    q = {cid: cc_count_for_population(c.population, config) for cid, c in by_id.items()}
    forbidden_pairs = {
        (c.origin_id, c.destination_id) for c in (compatibilities or []) if c.allowed != 1
    }

    assignments = [_match_codes(row, by_id) for row in assignments]
    assigned: dict[str, AssignmentRow] = {}
    unknown: list[str] = []
    duplicates: list[str] = []
    for row in assignments:
        if row.commune_id not in by_id:
            unknown.append(row.commune_id)
            continue
        if row.session_id is None:
            continue
        if row.commune_id in assigned:
            duplicates.append(row.commune_id)
            continue
        assigned[row.commune_id] = row

    missing = sorted(set(by_id) - set(assigned))
    sessions: dict[str, list[str]] = defaultdict(list)
    pivots: dict[str, str] = {}
    pivot_sets: dict[str, set[str]] = defaultdict(set)
    type_sets: dict[str, set[str]] = defaultdict(set)
    minutes: dict[str, float] = {}
    off_matrix: list[str] = []
    incompatible: list[str] = []
    for cid, row in assigned.items():
        sessions[row.session_id].append(cid)
        if row.pivot_id:
            pivot_sets[row.session_id].add(row.pivot_id)
            pivots.setdefault(row.session_id, row.pivot_id)
        if row.session_type:
            type_sets[row.session_id].add(row.session_type.upper())
        if (cid, row.pivot_id) in forbidden_pairs:
            incompatible.append(cid)
        if (cid, row.pivot_id) in tau:
            minutes[cid] = float(tau[(cid, row.pivot_id)])
        elif row.pivot_id == cid:
            # Diagonale absente de la matrice : 0 min par défaut (D-029).
            minutes[cid] = 0.0
        else:
            # Trajet interdit par le modèle (a_ij = 0) ; le temps du fichier
            # ne sert qu'aux indicateurs.
            off_matrix.append(cid)
            if row.file_minutes is not None:
                minutes[cid] = row.file_minutes

    session_type: dict[str, str] = {}
    for sid in sessions:
        pivot = by_id.get(pivots.get(sid, ""))
        declared = sorted(type_sets.get(sid, ()))
        session_type[sid] = declared[0] if len(declared) == 1 else (pivot.category if pivot else "PC")
    mixed_pivots = sorted(sid for sid in sessions if len(pivot_sets.get(sid, ())) > 1)
    bad_types = sorted(
        sid
        for sid in sessions
        if len(type_sets.get(sid, ())) > 1 or not type_sets.get(sid, set()) <= {"PC", "TPC"}
    )
    sessions_per_pivot: dict[str, int] = defaultdict(int)
    for sid, pivot_id in pivots.items():
        sessions_per_pivot[pivot_id] += 1
    over_slots = sorted(
        pid
        for pid, count in sessions_per_pivot.items()
        if pid in by_id and count > len(slots_for_commune(by_id[pid], config))
    )

    load = {sid: sum(q[cid] for cid in members) for sid, members in sessions.items()}
    off_matrix_set = set(off_matrix)
    over_t = sorted(cid for cid, m in minutes.items() if m > params.T and cid not in off_matrix_set)
    over_q = sorted(sid for sid, cc in load.items() if cc > params.Q)
    under_l = sorted(sid for sid, cc in load.items() if cc < params.L)
    pc_in_tpc = sorted(
        cid
        for cid, row in assigned.items()
        if by_id[cid].category == "PC" and session_type[row.session_id] == "TPC"
    )
    n_pc = sum(1 for t in session_type.values() if t == "PC")
    n_tpc = sum(1 for t in session_type.values() if t == "TPC")
    budgets = params.formation_budgets
    unknown_pivot = sorted(sid for sid in sessions if pivots.get(sid) not in by_id)

    # Objectif : trajets connus de la matrice seulement, comme le modèle.
    travel = sum(q[cid] * m for cid, m in minutes.items() if cid not in off_matrix_set)
    eligibility = 0
    infinite_pivots: list[str] = []
    for sid, pivot_id in pivots.items():
        pivot = by_id.get(pivot_id)
        if pivot is None:
            continue
        e_pc, e_tpc = eligibility_costs_for_population(pivot.population, config)
        cost = e_tpc if session_type[sid] == "TPC" else e_pc
        if cost >= params.eligibility_costs.infinity:
            infinite_pivots.append(f"{sid} ({pivot.name})")
        else:
            eligibility += cost
    mixing = sum(
        q[cid]
        for sid, members in sessions.items()
        if session_type[sid] == "PC"
        for cid in members
        if by_id[cid].category == "TPC"
    )
    weights = params.objective_weights

    pivot_ids = set(pivots.values())
    pivots_in_own = sum(
        1 for pid in pivot_ids if pid in assigned and pivots.get(assigned[pid].session_id) == pid
    )
    values = list(minutes.values())

    return EvaluationResult(
        name=name,
        source=source,
        indicators={
            "communes": len(by_id),
            "communes_affectees": len(assigned),
            "communes_non_affectees": len(missing),
            "cc_affectes": sum(q[cid] for cid in assigned),
            "sessions": len(sessions),
            "sessions_pc": n_pc,
            "sessions_tpc": n_tpc,
            "temps_moyen_min": round(sum(values) / len(values), 2) if values else None,
            "temps_max_min": round(max(values), 2) if values else None,
            "trajets_plus_45_min": sum(1 for m in values if m > 45),
            "remplissage_moyen_cc": round(sum(load.values()) / len(load), 2) if load else None,
            "pivots_dans_leur_session": f"{pivots_in_own}/{len(pivot_ids)}",
            "temps_hors_matrice": len(off_matrix),
            "pivots_pc_cout_infini": len(infinite_pivots),
        },
        violations={
            "C-01 commune non affectée": len(missing),
            "C-01 commune affectée deux fois": len(duplicates),
            "C-03 capacité Q dépassée": len(over_q),
            "C-03 remplissage sous L": len(under_l),
            "C-05 budget PC f dépassé": max(0, n_pc - budgets.f),
            "C-06 budget TPC k dépassé": max(0, n_tpc - budgets.k),
            "C-05+C-06 budget total B dépassé": max(0, len(sessions) - budgets.B),
            "D-008 trajet au-delà de T": len(over_t),
            "D-008 trajet absent de la matrice": len(off_matrix),
            "b_ij compatibilité interdite": len(incompatible),
            "M_j slots du pivot dépassés": len(over_slots),
            "C-08 commune PC en session TPC": len(pc_in_tpc),
            "session à plusieurs pivots": len(mixed_pivots),
            "type de session incohérent": len(bad_types),
            "pivot inconnu": len(unknown_pivot),
            "commune inconnue des données": len(unknown),
        },
        objective={
            "trajet_minutes_x_cc": round(travel, 2),
            "eligibilite": eligibility,
            "mixite_cc_tpc_en_session_pc": mixing,
            "total": round(weights.w_t * travel + weights.w_e * eligibility + weights.w_m * mixing, 2),
            "poids": {"w_t": weights.w_t, "w_e": weights.w_e, "w_m": weights.w_m},
        },
        details={
            "non_affectees": missing,
            "trajets_au_dela_de_T": over_t,
            "sessions_sur_capacite": over_q,
            "sessions_sous_L": under_l,
            "pc_en_session_tpc": pc_in_tpc,
            "pivots_cout_infini": infinite_pivots,
            "temps_hors_matrice": sorted(off_matrix),
            "compatibilites_interdites": sorted(incompatible),
            "pivots_au_dela_de_M_j": over_slots,
            "sessions_a_plusieurs_pivots": mixed_pivots,
            "sessions_type_incoherent": bad_types,
        },
        parameters_used={"T": params.T, "Q": params.Q, "L": params.L},
    )


def write_evaluation(result: EvaluationResult, output_dir: Path) -> dict[str, Path]:
    """Écrit le bilan en JSON et en Markdown."""

    output_dir.mkdir(parents=True, exist_ok=True)
    slug = _slug(result.name)
    json_path = output_dir / f"evaluation_{slug}.json"
    md_path = output_dir / f"evaluation_{slug}.md"
    json_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        f"# Évaluation : {result.name}",
        "",
        f"Fichier : `{result.source}`",
        "",
        f"**Réalisable au sens du modèle : {'oui' if result.is_feasible else 'non'}**",
        "",
        "| Indicateur | Valeur |",
        "|---|---:|",
        *[f"| {key} | {value} |" for key, value in result.indicators.items()],
        "",
        "| Contrôle | Écarts |",
        "|---|---:|",
        *[f"| {key} | {value} |" for key, value in result.violations.items()],
        "",
        "| Objectif | Valeur |",
        "|---|---:|",
        *[f"| {key} | {value} |" for key, value in result.objective.items() if key != "poids"],
        "",
    ]
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": json_path, "markdown": md_path}


def write_comparison(results: list[EvaluationResult], output_dir: Path) -> dict[str, Path]:
    """Écrit un tableau comparatif (CSV et Markdown) de plusieurs solutions."""

    output_dir.mkdir(parents=True, exist_ok=True)
    columns = [
        ("Méthode", lambda r: r.name),
        ("Réalisable", lambda r: "oui" if r.is_feasible else "non"),
        ("Affectées", lambda r: r.indicators["communes_affectees"]),
        ("Non affectées", lambda r: r.indicators["communes_non_affectees"]),
        (
            "Sessions (PC+TPC)",
            lambda r: (
                f"{r.indicators['sessions']} ({r.indicators['sessions_pc']}+{r.indicators['sessions_tpc']})"
            ),
        ),
        ("Temps moyen", lambda r: r.indicators["temps_moyen_min"]),
        ("Temps max", lambda r: r.indicators["temps_max_min"]),
        ("Trajet min×CC", lambda r: r.objective["trajet_minutes_x_cc"]),
        ("Trajets > 45 min", lambda r: r.indicators["trajets_plus_45_min"]),
        ("Pivots dans leur session", lambda r: r.indicators["pivots_dans_leur_session"]),
        ("Coût des pivots (éligibilité)", lambda r: r.objective["eligibilite"]),
        ("Objectif", lambda r: r.objective["total"]),
        ("Écarts aux contraintes", lambda r: sum(r.violations.values())),
        ("dont sessions sous L", lambda r: r.violations["C-03 remplissage sous L"]),
        ("Pivots PC < 500 hab.", lambda r: r.indicators["pivots_pc_cout_infini"]),
    ]
    results = sorted(
        results,
        key=lambda r: (not r.is_feasible, r.indicators["pivots_pc_cout_infini"] > 0, r.objective["total"]),
    )
    csv_path = output_dir / "comparaison.csv"
    md_path = output_dir / "comparaison.md"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([title for title, _ in columns])
        for result in results:
            writer.writerow([getter(result) for _, getter in columns])
    header = "| " + " | ".join(title for title, _ in columns) + " |"
    lines = [
        "# Comparaison des méthodes",
        "",
        "Toutes les solutions sont mesurées avec les mêmes règles que le modèle CP-SAT "
        "(T, Q, L, budgets, poids de la configuration). Classement : solutions réalisables "
        "d'abord, puis objectif croissant (plus bas = meilleur). L'objectif n'est comparable "
        "qu'entre solutions réalisables : une commune non affectée ne coûte rien. Les pivots PC "
        "de moins de 500 habitants (coût « infini » dans le modèle, Q12) sont comptés à part "
        "et exclus de l'objectif.",
        "",
        f"Paramètres de jugement : T = {results[0].parameters_used['T']} min, "
        f"Q = {results[0].parameters_used['Q']}, L = {results[0].parameters_used['L']}."
        if results and results[0].parameters_used
        else "",
        "",
        "Ne pas lire l'objectif seul : il additionne les trajets (w_t × minutes × CC) et le coût "
        "des pivots (w_e × éligibilité), qui peut dominer. Comparer aussi le temps moyen, les "
        "trajets de plus de 45 min et le coût des pivots.",
        "",
        header,
        "|" + "---|" * len(columns),
        *["| " + " | ".join(str(getter(r)) for _, getter in columns) + " |" for r in results],
        "",
    ]
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"csv": csv_path, "markdown": md_path}


def _code(value: Any) -> str:
    text = _text(value) or ""
    if text.endswith(".0"):
        text = text[:-2]
    return text


def _match_codes(row: AssignmentRow, by_id: dict[str, Commune]) -> AssignmentRow:
    """Rétablit le zéro initial perdu par un tableur (``1104`` → ``01104``)."""

    def fix(code: str | None) -> str | None:
        if code is None or code in by_id:
            return code
        padded = code.zfill(5)
        return padded if padded in by_id else code

    return AssignmentRow(
        fix(row.commune_id) or row.commune_id,
        row.session_id,
        fix(row.pivot_id),
        row.session_type,
        row.file_minutes,
    )


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _float(value: Any) -> float | None:
    text = _text(value)
    if text is None:
        return None
    try:
        return float(text.replace(",", "."))
    except ValueError:
        return None


def _slug(name: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in name.lower()).strip("-")
