"""Menu de solutions contrastées (conception : ``02-modele/menu-de-solutions.md``).

Au lieu d'une seule solution qui dépend de poids difficiles à fixer, on
produit quelques solutions qui privilégient chacune un critère différent,
puis on les présente côte à côte au SES :

- ``reference`` : objectif pondéré actuel (w_t, w_e, w_m) ;
- ``sobre`` : le moins de sessions possible, puis objectif pondéré ;
- ``trajet`` : le plus petit total de minutes × CC, puis objectif pondéré ;
- ``equite`` : le plus petit pire trajet, puis objectif pondéré.

Chaque profil non pondéré est résolu en deux étapes (ordre lexicographique) :
l'étape 1 minimise le critère du profil ; l'étape 2 fixe ce critère à sa
meilleure valeur (plus une tolérance) et minimise l'objectif pondéré, en
partant de la solution de l'étape 1. Toutes les contraintes C-01 à C-09
restent dures. Dans tous les profils, un pivot de coût « infini »
(PC de moins de 500 habitants, D-030) est interdit au lieu d'être pénalisé :
le 10⁹ du modèle a ce sens-là, et le solveur n'a plus à le découvrir.

Le modèle de ``solve`` n'est pas modifié (D-031).
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ortools.sat.python import cp_model

from cc_formation_optimizer.config import OptimizerConfig
from cc_formation_optimizer.model_builder import ModelBundle, build_model
from cc_formation_optimizer.parameters import DerivedParameters
from cc_formation_optimizer.solution_extractor import ExtractedSolution, extract_solution
from cc_formation_optimizer.solver import SolveResult
from cc_formation_optimizer.validation import SolutionValidationError, validate_solution


@dataclass(frozen=True)
class Profil:
    """Un point de vue sur le problème : le critère optimisé en premier."""

    nom: str
    libelle: str
    critere: str | None
    question: str


PROFILS: dict[str, Profil] = {
    "reference": Profil(
        "reference",
        "Référence (objectif pondéré)",
        None,
        "Que donne le modèle actuel, avec ses poids ?",
    ),
    "sobre": Profil(
        "sobre",
        "Moins de sessions",
        "sessions",
        "Combien de sessions peut-on économiser, et à quel prix en trajets ? (Q06)",
    ),
    "trajet": Profil(
        "trajet",
        "Trajet total minimal",
        "trajet",
        "Quel est le plus petit temps de trajet cumulé possible, sans regarder le coût des pivots ?",
    ),
    "equite": Profil(
        "equite",
        "Pire trajet minimal",
        "pire_trajet",
        "Peut-on éviter les très longs trajets, et que coûte cette équité ? (Q05)",
    ),
}

CRITERES_LIBELLES = {
    "sessions": "sessions ouvertes",
    "trajet": "minutes × CC",
    "pire_trajet": "minutes (pire trajet)",
}


@dataclass
class Etape:
    """Bilan d'une résolution CP-SAT : sert d'indicateur de qualité."""

    objectif: str
    statut: str
    valeur: float | None
    borne: float | None
    temps_s: float

    @property
    def ecart_pct(self) -> float | None:
        """Écart prouvé entre la solution et la borne du solveur (0 = optimum prouvé)."""

        if self.valeur is None or self.borne is None:
            return None
        if self.valeur == 0:
            return 0.0
        return round(100 * max(0.0, self.valeur - self.borne) / abs(self.valeur), 3)


@dataclass
class ResultatProfil:
    """Solution d'un profil, ses étapes et ses indicateurs."""

    profil: Profil
    etapes: list[Etape] = field(default_factory=list)
    limite_critere: float | None = None
    solution: ExtractedSolution | None = None
    bundle: ModelBundle | None = None
    resultat_solveur: SolveResult | None = None
    validation_ok: bool = False
    indicateurs: dict[str, Any] = field(default_factory=dict)
    domine_par: list[str] = field(default_factory=list)
    erreur_validation: str | None = None


def resoudre_menu(
    derived: DerivedParameters,
    config: OptimizerConfig,
    communes: list,
    profils: list[str] | None = None,
    temps_par_etape: float = 300.0,
    tolerance_pct: float = 0.0,
) -> list[ResultatProfil]:
    """Résout chaque profil demandé et renvoie les solutions validées.

    Parameters
    ----------
    derived : DerivedParameters
        Données du modèle (``build_derived_parameters``).
    config : OptimizerConfig
        Configuration : contraintes, poids, options du solveur.
    communes : list[Commune]
        Communes, pour l'extraction de la solution.
    profils : list[str] | None
        Noms des profils (``PROFILS``) ; tous par défaut.
    temps_par_etape : float
        Limite de temps de chaque résolution, en secondes.
    tolerance_pct : float
        Marge laissée sur le critère du profil à l'étape 2 (en %). 0 :
        ordre lexicographique strict.
    """

    noms = profils or list(PROFILS)
    inconnus = [nom for nom in noms if nom not in PROFILS]
    if inconnus:
        raise ValueError(f"Profil(s) inconnu(s) : {', '.join(inconnus)}. Choix : {', '.join(PROFILS)}.")
    resultats = [_resoudre_profil(PROFILS[nom], derived, config, communes, temps_par_etape, tolerance_pct) for nom in noms]
    _marquer_domines(resultats)
    return resultats


def _resoudre_profil(
    profil: Profil,
    derived: DerivedParameters,
    config: OptimizerConfig,
    communes: list,
    temps_par_etape: float,
    tolerance_pct: float,
) -> ResultatProfil:
    bundle = build_model(derived, config)
    model = bundle.model
    interdire_pivots_infinis(bundle, config)
    pire = ajouter_pire_trajet(bundle, config)
    criteres = {
        "sessions": sum(bundle.y.values()),
        "trajet": bundle.objective_terms["travel"],
        "pire_trajet": pire,
    }
    poids = config.parameters.objective_weights
    pondere = (
        poids.w_t * bundle.objective_terms["travel"]
        + poids.w_e * bundle.objective_terms["eligibility"]
        + poids.w_m * bundle.objective_terms["mixing"]
    )
    resultat = ResultatProfil(profil=profil, bundle=bundle)

    if profil.critere is not None:
        model.Minimize(criteres[profil.critere])
        solver, etape = _resoudre(model, config, temps_par_etape, f"min {profil.critere}")
        resultat.etapes.append(etape)
        if etape.valeur is None:
            return resultat
        limite = math.floor(etape.valeur * (1 + tolerance_pct / 100) + 1e-9)
        resultat.limite_critere = limite
        model.Add(criteres[profil.critere] <= limite)
        _indiquer_solution(model, bundle, pire, solver)

    model.Minimize(pondere)
    solver, etape = _resoudre(model, config, temps_par_etape, "min objectif pondéré")
    resultat.etapes.append(etape)
    if etape.valeur is None:
        return resultat

    solve_result = SolveResult(
        status=etape.statut, objective_value=etape.valeur, solver=solver, wall_time_seconds=etape.temps_s
    )
    resultat.resultat_solveur = solve_result
    resultat.solution = extract_solution(bundle, solve_result, communes, config)
    try:
        resultat.validation_ok = validate_solution(resultat.solution, bundle, config).is_valid
    except SolutionValidationError as exc:
        resultat.validation_ok = False
        resultat.erreur_validation = str(exc)
    resultat.indicateurs = indicateurs(resultat.solution)
    return resultat


def interdire_pivots_infinis(bundle: ModelBundle, config: OptimizerConfig) -> int:
    """Interdit les types de session dont le coût de pivot vaut l'« infini » ; renvoie le nombre de slots touchés."""

    infini = config.parameters.eligibility_costs.infinity
    derived = bundle.derived
    touches = 0
    for (pivot_id, slot_index), y in bundle.y.items():
        z = bundle.z[(pivot_id, slot_index)]
        if derived.e_j_PC[pivot_id] >= infini:
            bundle.model.Add(y - z <= 0)  # pas de session PC sur ce pivot
            touches += 1
        if derived.e_j_TPC[pivot_id] >= infini:
            bundle.model.Add(z == 0)  # pas de session TPC sur ce pivot
            touches += 1
    return touches


def ajouter_pire_trajet(bundle: ModelBundle, config: OptimizerConfig) -> cp_model.IntVar:
    """Ajoute la variable « pire trajet » (minutes) : majorant du trajet de chaque commune."""

    derived = bundle.derived
    borne = max([int(t) for t in derived.tau_ij.values()] + [config.parameters.T, 0])
    pire = bundle.model.NewIntVar(0, borne, "pire_trajet")
    par_commune: dict[str, list] = {}
    for (commune_id, pivot_id, _), variable in bundle.x.items():
        par_commune.setdefault(commune_id, []).append(int(derived.tau_ij[(commune_id, pivot_id)]) * variable)
    for termes in par_commune.values():
        bundle.model.Add(pire >= sum(termes))
    return pire


def _resoudre(
    model: cp_model.CpModel, config: OptimizerConfig, temps: float, objectif: str
) -> tuple[cp_model.CpSolver, Etape]:
    solver = cp_model.CpSolver()
    options = config.solver or {}
    solver.parameters.max_time_in_seconds = float(temps)
    if options.get("num_workers"):
        solver.parameters.num_search_workers = int(options["num_workers"])
    if options.get("random_seed") is not None:
        solver.parameters.random_seed = int(options["random_seed"])
    code = solver.Solve(model)
    trouve = code in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    etape = Etape(
        objectif=objectif,
        statut=solver.StatusName(code),
        valeur=solver.ObjectiveValue() if trouve else None,
        borne=solver.BestObjectiveBound() if trouve else None,
        temps_s=round(solver.WallTime(), 2),
    )
    return solver, etape


def _indiquer_solution(model: cp_model.CpModel, bundle: ModelBundle, pire, solver: cp_model.CpSolver) -> None:
    """Donne la solution de l'étape 1 comme point de départ de l'étape 2."""

    model.ClearHints()
    for variables in (bundle.x, bundle.y, bundle.z, bundle.d):
        for variable in variables.values():
            model.AddHint(variable, solver.Value(variable))
    model.AddHint(pire, solver.Value(pire))


def indicateurs(solution: ExtractedSolution) -> dict[str, Any]:
    """Indicateurs lisibles par le SES, calculés depuis la solution extraite."""

    temps = [a.temps_trajet_minutes for a in solution.assignments]
    sessions = solution.sessions
    return {
        "sessions": len(sessions),
        "sessions_pc": sum(1 for s in sessions if s.type_session == "PC"),
        "sessions_tpc": sum(1 for s in sessions if s.type_session == "TPC"),
        "temps_moyen_min": round(sum(temps) / len(temps), 2) if temps else None,
        "temps_max_min": max(temps) if temps else None,
        "trajets_plus_45_min": sum(1 for t in temps if t > 45),
        "trajet_min_x_cc": solution.objective.Obj_trajet,
        "eligibilite": solution.objective.Obj_eligibilite,
        "mixite": solution.objective.Obj_mixite,
        "objectif_pondere": solution.objective.objectif_total,
        "remplissage_moyen_cc": round(sum(s.nombre_CC for s in sessions) / len(sessions), 2) if sessions else None,
    }


# Critères « plus petit = mieux » utilisés pour la dominance et pour les poids.
CRITERES_COMPARES = ("sessions", "trajet_min_x_cc", "temps_max_min", "eligibilite", "mixite")


def _marquer_domines(resultats: list[ResultatProfil]) -> None:
    """Signale les profils dont la solution est battue sur tous les critères par une autre."""

    valides = [r for r in resultats if r.indicateurs]
    for r in valides:
        a = [r.indicateurs[c] for c in CRITERES_COMPARES]
        for autre in valides:
            if autre is r:
                continue
            b = [autre.indicateurs[c] for c in CRITERES_COMPARES]
            if a == b:
                if resultats.index(autre) < resultats.index(r):
                    r.domine_par.append(f"identique à {autre.profil.nom}")
                continue
            if all(y <= x for x, y in zip(a, b)) and any(y < x for x, y in zip(a, b)):
                r.domine_par.append(autre.profil.nom)


COLONNES_MENU = (
    "profil",
    "libelle",
    "critere_prioritaire",
    "valeur_critere",
    "limite_critere",
    "statut_etape_1",
    "ecart_etape_1_pct",
    "statut_etape_2",
    "ecart_etape_2_pct",
    "validation",
    "sessions",
    "sessions_pc",
    "sessions_tpc",
    "temps_moyen_min",
    "temps_max_min",
    "trajets_plus_45_min",
    "trajet_min_x_cc",
    "eligibilite",
    "mixite",
    "objectif_pondere",
    "remplissage_moyen_cc",
    "domine_par",
)


def ligne_menu(r: ResultatProfil) -> dict[str, Any]:
    """Une ligne du tableau ``menu.csv``."""

    etape1 = r.etapes[0] if r.profil.critere is not None and r.etapes else None
    etape2 = r.etapes[-1] if r.etapes and (r.profil.critere is None or len(r.etapes) == 2) else None
    ligne = {
        "profil": r.profil.nom,
        "libelle": r.profil.libelle,
        "critere_prioritaire": r.profil.critere or "objectif pondéré",
        "valeur_critere": etape1.valeur if etape1 else "",
        "limite_critere": r.limite_critere if r.limite_critere is not None else "",
        "statut_etape_1": etape1.statut if etape1 else "",
        "ecart_etape_1_pct": etape1.ecart_pct if etape1 else "",
        "statut_etape_2": etape2.statut if etape2 else "non résolue",
        "ecart_etape_2_pct": etape2.ecart_pct if etape2 else "",
        "validation": "OK" if r.validation_ok else ("ÉCHEC" if r.solution else "pas de solution"),
        "domine_par": " ".join(r.domine_par),
    }
    for cle in COLONNES_MENU:
        if cle not in ligne:
            ligne[cle] = r.indicateurs.get(cle, "")
    return ligne


def ecrire_menu(resultats: list[ResultatProfil], dossier: Path, tolerance_pct: float) -> dict[str, Path]:
    """Écrit ``menu.csv`` et ``menu.md`` (fiche comparative pour le SES)."""

    dossier.mkdir(parents=True, exist_ok=True)
    lignes = [ligne_menu(r) for r in resultats]
    csv_path = dossier / "menu.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLONNES_MENU)
        writer.writeheader()
        writer.writerows(lignes)

    entetes = [
        ("Profil", "libelle"),
        ("Sessions (PC+TPC)", None),
        ("Temps moyen", "temps_moyen_min"),
        ("Pire trajet", "temps_max_min"),
        ("Trajets > 45 min", "trajets_plus_45_min"),
        ("Minutes × CC", "trajet_min_x_cc"),
        ("Coût des pivots", "eligibilite"),
        ("Mixité", "mixite"),
        ("Objectif pondéré", "objectif_pondere"),
        ("Écart prouvé", None),
        ("Dominée par", "domine_par"),
    ]

    def cellule(ligne: dict[str, Any], titre: str, cle: str | None) -> str:
        if titre == "Sessions (PC+TPC)":
            return f"{ligne['sessions']} ({ligne['sessions_pc']}+{ligne['sessions_tpc']})" if ligne["sessions"] != "" else "–"
        if titre == "Écart prouvé":
            ecarts = [ligne["ecart_etape_1_pct"], ligne["ecart_etape_2_pct"]]
            return " / ".join(f"{e} %" for e in ecarts if e != "") or "–"
        valeur = ligne[cle]
        return str(valeur) if valeur != "" else "–"

    md = [
        "# Menu de solutions contrastées",
        "",
        "Chaque ligne est une solution **réalisable** (contraintes C-01 à C-09 respectées, validation "
        "indépendante) qui privilégie un critère différent. Aucune n'est « la » bonne : le choix revient "
        "au SES. Conception : `02-modele/menu-de-solutions.md`.",
        "",
        "| " + " | ".join(t for t, _ in entetes) + " |",
        "|" + "---|" * len(entetes),
        *["| " + " | ".join(cellule(l, t, c) for t, c in entetes) + " |" for l in lignes],
        "",
        "## Lecture",
        "",
    ]
    for r in resultats:
        md.append(f"- **{r.profil.libelle}** : {r.profil.question}")
    md += [
        "",
        "## Qualité du calcul",
        "",
        "« Écart prouvé » : distance entre la solution et la borne du solveur, étape 1 puis étape 2 "
        "(0 % = optimum prouvé). Un écart à l'étape 1 signifie que le critère du profil n'est peut-être "
        "pas à son meilleur : relancer avec plus de temps (`--temps-par-etape`).",
        f"Tolérance sur le critère prioritaire à l'étape 2 : {tolerance_pct:g} %.",
        "Dans tous les profils, les pivots de coût « infini » (PC de moins de 500 habitants) sont interdits.",
        "",
        "Une solution « dominée » est battue sur tous les critères (sessions, minutes × CC, pire trajet, "
        "coût des pivots, mixité) par une autre du menu : on peut l'écarter. Une solution « identique » "
        "a les mêmes valeurs qu'une autre : ce critère n'apporte pas de choix nouveau sur ces données.",
        "",
        "## Étapes",
        "",
        "| Profil | Étape | Statut | Valeur | Borne | Écart | Temps (s) |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in resultats:
        for e in r.etapes:
            md.append(
                f"| {r.profil.nom} | {e.objectif} | {e.statut} | {e.valeur} | {e.borne} | "
                f"{e.ecart_pct if e.ecart_pct is not None else '–'} % | {e.temps_s} |"
            )
    md_path = dossier / "menu.md"
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")
    return {"csv": csv_path, "markdown": md_path}
