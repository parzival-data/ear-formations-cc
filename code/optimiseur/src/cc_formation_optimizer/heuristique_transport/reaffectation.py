"""Réaffectation optimale des communes à des sessions fixées.

On garde les sessions d'une solution existante (pivot et type), on peut en
fermer ou en ouvrir, puis on réaffecte toutes les communes par le flot de
:mod:`reseau`. Une commune à 2 CC que le flot couperait en deux est réparée :
on la fixe entière dans la session la moins chère, puis on relance le flot.
"""

from __future__ import annotations

import csv
import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cc_formation_optimizer.config import OptimizerConfig
from cc_formation_optimizer.domain import Commune
from cc_formation_optimizer.evaluation import AssignmentRow
from cc_formation_optimizer.export import ASSIGNMENT_COLUMNS
from cc_formation_optimizer.heuristique_transport.reseau import (
    PENALITE_NON_AFFECTE,
    ResultatFlot,
    SessionFixe,
    cout_arc,
    resoudre_flot,
)
from cc_formation_optimizer.parameters import DerivedParameters


class ErreurReaffectation(ValueError):
    """Sessions de départ ou modifications demandées incohérentes."""


@dataclass
class Reaffectation:
    """Solution réaffectée et son bilan.

    Attributes
    ----------
    sessions : list[SessionFixe]
        Sessions retenues (les sessions restées vides sont retirées).
    affectation : dict[str, str | None]
        Session de chaque commune, ``None`` si elle n'a pas pu être affectée.
    sessions_vides : list[str]
        Sessions demandées mais qui n'ont reçu aucune commune.
    deficits : dict[str, int]
        CC manquantes pour atteindre ``L`` dans les sessions sous-remplies.
    communes_reparees : list[str]
        Communes à 2 CC que le flot avait coupées, fixées entières.
    objectif : dict[str, int]
        ``trajet``, ``eligibilite``, ``mixite`` (non pondérés) et ``total``
        pondéré comme dans le CP-SAT.
    alertes : list[str]
        Écarts aux règles que le flot ne contrôle pas (budgets, emplacements).
    """

    sessions: list[SessionFixe]
    affectation: dict[str, str | None]
    sessions_vides: list[str] = field(default_factory=list)
    deficits: dict[str, int] = field(default_factory=dict)
    communes_reparees: list[str] = field(default_factory=list)
    objectif: dict[str, int] = field(default_factory=dict)
    alertes: list[str] = field(default_factory=list)


def sessions_depuis_solution(
    rows: list[AssignmentRow],
    communes: list[Commune],
) -> list[SessionFixe]:
    """Reprend les sessions (pivot, type) d'une solution lue par ``read_assignments``.

    Le type d'une session est celui écrit dans le fichier, sinon la catégorie
    du pivot (même règle que ``evaluate``).
    """

    by_id = {commune.commune_id: commune for commune in communes}
    pivots: dict[str, str] = {}
    types: dict[str, str] = {}
    for row in rows:
        if not row.session_id or not row.pivot_id:
            continue
        pivots.setdefault(row.session_id, row.pivot_id)
        if row.session_type:
            types.setdefault(row.session_id, row.session_type.upper())
    sessions = []
    for session_id in sorted(pivots):
        pivot_id = pivots[session_id]
        if pivot_id not in by_id:
            raise ErreurReaffectation(f"Pivot {pivot_id} de la session {session_id} absent des données.")
        type_session = types.get(session_id) or by_id[pivot_id].category
        sessions.append(SessionFixe(session_id, pivot_id, type_session))
    return sessions


def modifier_sessions(
    sessions: list[SessionFixe],
    fermer: list[str],
    ouvrir: list[str],
    communes: list[Commune],
) -> list[SessionFixe]:
    """Ferme des sessions par identifiant et en ouvre de nouvelles (``PIVOT`` ou ``PIVOT:TYPE``).

    Une session ouverte sans type est de type PC (elle accepte toutes les communes).
    """

    by_id = {commune.commune_id: commune for commune in communes}
    existantes = {session.id_session for session in sessions}
    inconnues = [session_id for session_id in fermer if session_id not in existantes]
    if inconnues:
        raise ErreurReaffectation(f"Sessions à fermer inconnues : {', '.join(inconnues)}.")
    resultat = [session for session in sessions if session.id_session not in set(fermer)]
    for rang, spec in enumerate(ouvrir, start=1):
        pivot_id, _, type_session = spec.partition(":")
        pivot_id = pivot_id.strip()
        if pivot_id not in by_id and pivot_id.zfill(5) in by_id:
            pivot_id = pivot_id.zfill(5)
        if pivot_id not in by_id:
            raise ErreurReaffectation(f"Pivot à ouvrir inconnu : {pivot_id}.")
        type_session = (type_session or "PC").strip().upper()
        if type_session not in ("PC", "TPC"):
            raise ErreurReaffectation(f"Type de session inconnu pour {spec} : PC ou TPC attendu.")
        resultat.append(SessionFixe(f"N{rang}_{pivot_id}", pivot_id, type_session))
    return resultat


def reaffecter(
    derived: DerivedParameters,
    config: OptimizerConfig,
    sessions: list[SessionFixe],
) -> Reaffectation:
    """Réaffecte toutes les communes aux ``sessions`` à coût minimal.

    Parameters
    ----------
    derived : DerivedParameters
        Paramètres du modèle CP-SAT (mêmes règles que le solveur).
    config : OptimizerConfig
        ``L``, ``Q``, budgets et poids.
    sessions : list[SessionFixe]
        Sessions ouvertes.

    Returns
    -------
    Reaffectation
        Affectation entière (aucune commune coupée), bilan et alertes.
    """

    if not sessions:
        raise ErreurReaffectation("Aucune session ouverte.")
    ids = [session.id_session for session in sessions]
    if len(set(ids)) != len(ids):
        raise ErreurReaffectation("Identifiants de session en double.")
    by_session = {session.id_session: session for session in sessions}

    fixees: dict[str, str | None] = {}
    charges: dict[str, int] = {}
    reparees: list[str] = []
    resultat = _flot(derived, config, sessions, fixees, charges)
    while coupees := resultat.communes_coupees():
        commune_id = coupees[0]
        reparees.append(commune_id)
        choix = _meilleure_fixation(derived, config, sessions, by_session, fixees, charges, commune_id, resultat)
        fixees[commune_id] = choix
        if choix is not None:
            charges[choix] = charges.get(choix, 0) + derived.q_i[commune_id]
        resultat = _flot(derived, config, sessions, fixees, charges)

    affectation: dict[str, str | None] = dict(fixees)
    for commune_id in derived.C:
        if commune_id in affectation:
            continue
        destinations = resultat.flux.get(commune_id, {})
        affectation[commune_id] = next(iter(destinations)) if destinations else None

    charge_finale = Counter()
    for commune_id, session_id in affectation.items():
        if session_id is not None:
            charge_finale[session_id] += derived.q_i[commune_id]
    vides = [session_id for session_id in ids if charge_finale[session_id] == 0]
    retenues = [session for session in sessions if charge_finale[session.id_session] > 0]
    L = config.parameters.L
    deficits = {
        session.id_session: L - charge_finale[session.id_session]
        for session in retenues
        if charge_finale[session.id_session] < L
    }

    reaffectation = Reaffectation(
        sessions=retenues,
        affectation=affectation,
        sessions_vides=vides,
        deficits=deficits,
        communes_reparees=reparees,
    )
    reaffectation.objectif = calculer_objectif(derived, config, retenues, affectation)
    reaffectation.alertes = _alertes(derived, config, retenues)
    return reaffectation


def calculer_objectif(
    derived: DerivedParameters,
    config: OptimizerConfig,
    sessions: list[SessionFixe],
    affectation: dict[str, str | None],
) -> dict[str, int]:
    """Objectif du CP-SAT recalculé : trajet, éligibilité, mixité et total pondéré."""

    by_session = {session.id_session: session for session in sessions}
    trajet = 0
    mixite = 0
    for commune_id, session_id in affectation.items():
        if session_id is None:
            continue
        session = by_session[session_id]
        q = derived.q_i[commune_id]
        trajet += q * derived.tau_ij[(commune_id, session.pivot_id)]
        if session.type_session == "PC" and commune_id in derived.T:
            mixite += q
    eligibilite = sum(
        derived.e_j_TPC[s.pivot_id] if s.type_session == "TPC" else derived.e_j_PC[s.pivot_id] for s in sessions
    )
    weights = config.parameters.objective_weights
    total = weights.w_t * trajet + weights.w_e * eligibilite + weights.w_m * mixite
    return {"trajet": trajet, "eligibilite": eligibilite, "mixite": mixite, "total": total}


def _flot(
    derived: DerivedParameters,
    config: OptimizerConfig,
    sessions: list[SessionFixe],
    fixees: dict[str, str | None],
    charges: dict[str, int],
) -> ResultatFlot:
    libres = [commune_id for commune_id in derived.C if commune_id not in fixees]
    return resoudre_flot(derived, config, sessions, libres, charges)


def _meilleure_fixation(
    derived: DerivedParameters,
    config: OptimizerConfig,
    sessions: list[SessionFixe],
    by_session: dict[str, SessionFixe],
    fixees: dict[str, str | None],
    charges: dict[str, int],
    commune_id: str,
    resultat: ResultatFlot,
) -> str | None:
    """Session où fixer une commune coupée : celle qui minimise le coût total du flot relancé."""

    q = derived.q_i[commune_id]
    Q = config.parameters.Q
    touchees = sorted(resultat.flux.get(commune_id, {}), key=lambda s: -resultat.flux[commune_id][s])
    meilleur: tuple[int, str] | None = None
    for session_id in touchees:
        if charges.get(session_id, 0) + q > Q:
            continue
        cost = cout_arc(commune_id, by_session[session_id], derived, config)
        if cost is None:
            continue
        essai_fixees = {**fixees, commune_id: session_id}
        essai_charges = {**charges, session_id: charges.get(session_id, 0) + q}
        total = _flot(derived, config, sessions, essai_fixees, essai_charges).cout_total + q * cost
        if meilleur is None or total < meilleur[0]:
            meilleur = (total, session_id)
    if meilleur is None:
        return None
    sans = _flot(derived, config, sessions, {**fixees, commune_id: None}, charges).cout_total
    return None if sans + q * PENALITE_NON_AFFECTE < meilleur[0] else meilleur[1]


def _alertes(derived: DerivedParameters, config: OptimizerConfig, sessions: list[SessionFixe]) -> list[str]:
    alertes = []
    budgets = config.parameters.formation_budgets
    n_tpc = sum(1 for session in sessions if session.type_session == "TPC")
    n_pc = len(sessions) - n_tpc
    if n_pc > budgets.f:
        alertes.append(f"Budget PC dépassé : {n_pc} sessions PC pour f = {budgets.f}.")
    if n_tpc > budgets.k:
        alertes.append(f"Budget TPC dépassé : {n_tpc} sessions TPC pour k = {budgets.k}.")
    par_pivot = Counter(session.pivot_id for session in sessions)
    for pivot_id, nombre in sorted(par_pivot.items()):
        if nombre > derived.M_j.get(pivot_id, 0):
            alertes.append(f"Pivot {pivot_id} : {nombre} sessions pour {derived.M_j.get(pivot_id, 0)} emplacement(s).")
    infini = config.parameters.eligibility_costs.infinity
    for session in sessions:
        cost = derived.e_j_TPC[session.pivot_id] if session.type_session == "TPC" else derived.e_j_PC[session.pivot_id]
        if cost >= infini:
            alertes.append(f"Session {session.id_session} : pivot {session.pivot_id} interdit (coût {cost}).")
    return alertes


def ecrire_reaffectation(
    reaffectation: Reaffectation,
    communes: list[Commune],
    derived: DerivedParameters,
    output_dir: Path,
    depart: dict[str, str | None] | None = None,
    source: str = "",
) -> dict[str, Path]:
    """Écrit ``solutions/communes_affectees.csv`` (format CP-SAT) et le bilan.

    Parameters
    ----------
    reaffectation : Reaffectation
        Résultat de :func:`reaffecter`.
    communes : list[Commune]
        Données des communes (noms, populations...).
    derived : DerivedParameters
        Pour ``q_i`` et les temps de trajet.
    output_dir : Path
        Dossier racine ; ``solutions/`` et ``reports/`` y sont créés.
    depart : dict[str, str | None] | None
        Affectation de départ, pour compter les communes déplacées.
    source : str
        Fichier de départ, recopié dans le bilan.

    Returns
    -------
    dict[str, Path]
        Chemins écrits : ``assignments``, ``json``, ``markdown``.
    """

    solutions_dir = output_dir / "solutions"
    reports_dir = output_dir / "reports"
    solutions_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)
    by_id = {commune.commune_id: commune for commune in communes}
    by_session = {session.id_session: session for session in reaffectation.sessions}

    rows: list[dict[str, Any]] = []
    for commune in communes:
        session_id = reaffectation.affectation.get(commune.commune_id)
        session = by_session.get(session_id) if session_id else None
        pivot = by_id[session.pivot_id] if session else None
        rows.append(
            {
                "code_commune": commune.commune_id,
                "nom_commune": commune.name,
                "categorie": commune.category,
                "territoire_EAR": commune.territory_ear or "",
                "population": commune.population,
                "logements": commune.housing if commune.housing is not None else "",
                "nombre_CC": derived.q_i[commune.commune_id],
                "id_session": session_id or "",
                "code_pivot": session.pivot_id if session else "",
                "nom_pivot": pivot.name if pivot else "",
                "type_session": session.type_session if session else "",
                "temps_trajet_minutes": derived.tau_ij[(commune.commune_id, session.pivot_id)] if session else "",
                "is_pivot": bool(session and session.pivot_id == commune.commune_id),
                "is_same_territory_as_pivot": bool(pivot and pivot.territory_ear == commune.territory_ear),
                "alert_level": "",
                "alert_reasons": "",
            }
        )
    assignments_path = solutions_dir / "communes_affectees.csv"
    with assignments_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=ASSIGNMENT_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    deplacees = None
    if depart is not None:
        deplacees = sum(
            1
            for commune_id, session_id in reaffectation.affectation.items()
            if depart.get(commune_id) != session_id
        )
    non_affectees = sorted(c for c, s in reaffectation.affectation.items() if s is None)
    bilan = {
        "source": source,
        "sessions": len(reaffectation.sessions),
        "sessions_pc": sum(1 for s in reaffectation.sessions if s.type_session == "PC"),
        "sessions_tpc": sum(1 for s in reaffectation.sessions if s.type_session == "TPC"),
        "sessions_vides_retirees": reaffectation.sessions_vides,
        "sessions_sous_remplies": reaffectation.deficits,
        "communes_non_affectees": non_affectees,
        "communes_a_2_cc_reparees": reaffectation.communes_reparees,
        "communes_deplacees": deplacees,
        "objectif": reaffectation.objectif,
        "alertes": reaffectation.alertes,
    }
    json_path = reports_dir / "reaffectation.json"
    json_path.write_text(json.dumps(bilan, ensure_ascii=False, indent=2), encoding="utf-8")

    objectif = reaffectation.objectif
    lignes = [
        "# Réaffectation optimale à sessions fixées",
        "",
        f"Départ : `{source}`" if source else "Départ : sessions données directement.",
        "",
        "| Indicateur | Valeur |",
        "|---|---:|",
        f"| Sessions (PC / TPC) | {bilan['sessions']} ({bilan['sessions_pc']} / {bilan['sessions_tpc']}) |",
        f"| Communes non affectées | {len(non_affectees)} |",
        f"| Sessions sous le minimum L | {len(reaffectation.deficits)} |",
        f"| Sessions vides retirées | {len(reaffectation.sessions_vides)} |",
        f"| Communes à 2 CC réparées | {len(reaffectation.communes_reparees)} |",
        f"| Communes déplacées par rapport au départ | {deplacees if deplacees is not None else 'sans objet'} |",
        f"| Trajet (minutes × CC) | {objectif['trajet']} |",
        f"| Éligibilité | {objectif['eligibilite']} |",
        f"| Mixité (CC TPC en session PC) | {objectif['mixite']} |",
        f"| Objectif total (poids du CP-SAT) | {objectif['total']} |",
        "",
        "L'objectif est recalculé avec les poids de la configuration ; le bilan complet des contraintes "
        "est donné par `evaluate` (lancé automatiquement par `python lancer.py reaffectation`).",
    ]
    if reaffectation.alertes or non_affectees or reaffectation.deficits:
        lignes += ["", "## Alertes", ""]
        lignes += [f"- {alerte}" for alerte in reaffectation.alertes]
        lignes += [f"- Commune non affectée : {c}" for c in non_affectees]
        lignes += [f"- Session {s} : il manque {n} CC pour atteindre L" for s, n in reaffectation.deficits.items()]
    markdown_path = reports_dir / "reaffectation.md"
    markdown_path.write_text("\n".join(lignes) + "\n", encoding="utf-8")
    return {"assignments": assignments_path, "json": json_path, "markdown": markdown_path}
