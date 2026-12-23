"""Export cartographique HTML autonome de la solution validee."""

from __future__ import annotations

import json
import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cc_formation_optimizer.config import OptimizerConfig
from cc_formation_optimizer.data_loading import load_communes
from cc_formation_optimizer.domain import Commune
from cc_formation_optimizer.export import (
    build_assignment_export_rows,
    build_session_export_rows,
    build_statistics,
    mean_travel_per_cc,
)
from cc_formation_optimizer.model_builder import ModelBundle
from cc_formation_optimizer.solution_extractor import ExtractedSolution
from cc_formation_optimizer.validation import ValidationReport


# Memes dix couleurs que la carte de la page web (``web/app.js``), aucune proche du marron des massifs.
COULEURS = ("#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e", "#17becf", "#14285f", "#e377c2", "#7f7f7f", "#bcbd22")

# Copie de ``web/donnees/massifs.json`` (la carte est un fichier autonome) ; un test verifie l'egalite.
MASSIFS: dict[str, list[list[float]]] = {
    "Jura": [[46.42, 6.08], [46.27, 5.95], [46.12, 5.85]],
    "Aravis": [[46.01, 6.53], [45.9, 6.5], [45.78, 6.41]],
    "Bauges": [[45.76, 6.24], [45.66, 6.2], [45.57, 6.11]],
    "Chartreuse": [[45.46, 5.92], [45.33, 5.86], [45.24, 5.77]],
    "Belledonne": [[45.42, 6.17], [45.24, 6.08], [45.12, 5.9]],
    "Vercors": [[45.14, 5.63], [44.96, 5.55], [44.78, 5.48]],
    "Vanoise": [[45.42, 6.43], [45.27, 6.5], [45.28, 6.75], [45.41, 6.95]],
    "Écrins": [[45.01, 6.29], [44.92, 6.37], [44.82, 6.31]],
    "Pilat": [[45.43, 4.67], [45.37, 4.57], [45.31, 4.49]],
    "Vivarais": [[45.18, 4.4], [44.95, 4.21], [44.74, 4.1]],
    "Forez": [[45.85, 3.74], [45.65, 3.8], [45.47, 3.88]],
    "Sancy et chaîne des Puys": [[45.85, 2.96], [45.68, 2.92], [45.52, 2.81]],
    "Cantal": [[45.16, 2.6], [45.1, 2.69], [45.02, 2.79]],
}

# Motifs d'alerte des exports CSV, dits avec les mots du metier.
MOTIFS = {
    "commune affectee a un pivot d'un territoire different": "lieu de formation dans un autre territoire",
    "temps de trajet proche de T": "trajet long",
    "categorie commune differente du type de session": "commune TPC dans une session PC",
    "session proche de la capacite maximale": "session presque pleine",
    "session faiblement remplie": "session peu remplie",
    "temps_trajet_max proche de T": "trajet long pour au moins une commune",
    "session multi-territoires": "communes de plusieurs territoires",
    "forte mixite TPC dans session PC": "beaucoup de communes TPC dans une session PC",
    "pivot avec cout d'eligibilite eleve": "lieu de formation peu peuplé",
    "population tres dispersee": "communes de tailles très différentes",
}


class MapExportError(ValueError):
    """Erreur empechant l'export cartographique.

    Cette exception signale une solution non validee ou des exports existants
    manquants/invalides lors de la regeneration de la carte.
    """


@dataclass(frozen=True)
class MapExportResult:
    """Resultat de production de la carte HTML.

    Attributes
    ----------
    html_path : Path
        Chemin du fichier HTML cartographique produit.
    mapped_points : int
        Nombre de communes dessinees sur la carte.
    missing_coordinates : int
        Nombre de communes absentes de la carte faute de coordonnees.
    """

    html_path: Path
    mapped_points: int
    missing_coordinates: int


def export_solution_map(
    solution: ExtractedSolution,
    validation_report: ValidationReport,
    model_bundle: ModelBundle,
    config: OptimizerConfig,
    communes: list[Commune],
    output_dir: str | Path | None = None,
) -> MapExportResult:
    """Genere la carte HTML depuis une solution validee.

    La fonction ecrit ``solution_map.html`` dans le dossier ``maps`` sous la
    racine d'export. Les communes sans coordonnees restent listees dans la
    carte mais ne sont pas dessinees.

    Parameters
    ----------
    solution : ExtractedSolution
        Solution extraite a cartographier.
    validation_report : ValidationReport
        Rapport de validation associe.
    model_bundle : ModelBundle
        Modele utilise pour reconstruire les lignes d'export.
    config : OptimizerConfig
        Configuration contenant le dossier d'export et les seuils d'alerte.
    communes : list[Commune]
        Communes avec coordonnees eventuelles.
    output_dir : str | Path | None, default=None
        Racine de sortie optionnelle.

    Returns
    -------
    MapExportResult
        Chemin HTML et compteurs de points cartographies.

    Raises
    ------
    MapExportError
        Si la solution n'a pas passe la validation.
    """

    if not validation_report.is_valid:
        raise MapExportError("La solution n'a pas passe la validation; la carte ne sera pas produite.")

    root = Path(output_dir) if output_dir is not None else Path(config.exports.get("output_dir", "outputs"))
    maps_dir = root / "maps"
    maps_dir.mkdir(parents=True, exist_ok=True)
    html_path = maps_dir / "solution_map.html"

    commune_by_id = {commune.commune_id: commune for commune in communes}
    session_rows = build_session_export_rows(solution, model_bundle, config)
    assignment_rows = build_assignment_export_rows(solution, commune_by_id, config)
    statistics = build_statistics(solution, validation_report, config, session_rows, assignment_rows)
    points, missing = _build_points(solution, commune_by_id, config)
    summary = _build_summary(session_rows, points + missing, commune_by_id, config)
    global_stats = _build_global_stats(statistics, points + missing, missing, config)
    validation_checks = _build_validation_checks(validation_report, global_stats)

    html_path.write_text(
        _render_html(global_stats, validation_checks, points, summary, missing),
        encoding="utf-8",
    )
    return MapExportResult(html_path=html_path, mapped_points=len(points), missing_coordinates=len(missing))


def render_map_from_exports(
    config: OptimizerConfig,
    solution_dir: str | Path | None = None,
    sessions_path: str | Path | None = None,
    assignments_path: str | Path | None = None,
    stats_path: str | Path | None = None,
    output_path: str | Path | None = None,
) -> MapExportResult:
    """Regenere la carte HTML depuis des exports existants, sans resoudre.

    Parameters
    ----------
    config : OptimizerConfig
        Configuration utilisee pour recharger les communes et seuils d'alerte.
    solution_dir : str | Path | None, default=None
        Racine contenant ``solutions/`` et ``reports/``.
    sessions_path : str | Path | None, default=None
        Chemin optionnel du CSV des sessions.
    assignments_path : str | Path | None, default=None
        Chemin optionnel du CSV des communes affectees.
    stats_path : str | Path | None, default=None
        Chemin optionnel du JSON de statistiques.
    output_path : str | Path | None, default=None
        Chemin HTML de sortie.

    Returns
    -------
    MapExportResult
        Chemin HTML et compteurs de points cartographies.

    Raises
    ------
    MapExportError
        Si un export requis est absent ou invalide.
    """

    root = Path(solution_dir) if solution_dir is not None else Path(config.exports.get("output_dir", "outputs"))
    sessions_csv = Path(sessions_path) if sessions_path is not None else root / "solutions" / "sessions.csv"
    assignments_csv = Path(assignments_path) if assignments_path is not None else root / "solutions" / "communes_affectees.csv"
    statistics_json = Path(stats_path) if stats_path is not None else root / "reports" / "statistiques_solution.json"
    html_path = Path(output_path) if output_path is not None else root / "maps" / "solution_map.html"

    session_rows = _read_csv_dicts(sessions_csv)
    assignment_rows = _read_csv_dicts(assignments_csv)
    statistics = _read_json_dict(statistics_json)
    communes = load_communes(config)
    commune_by_id = {commune.commune_id: commune for commune in communes}

    points, missing = _build_points_from_export_rows(assignment_rows, session_rows, commune_by_id, config)
    summary = _build_summary(_coerce_session_rows(session_rows), points + missing, commune_by_id, config)
    global_stats = _build_global_stats(statistics, points + missing, missing, config)
    validation_checks = _build_validation_checks_from_statistics(global_stats)

    html_path.parent.mkdir(parents=True, exist_ok=True)
    html_path.write_text(
        _render_html(global_stats, validation_checks, points, summary, missing),
        encoding="utf-8",
    )
    return MapExportResult(html_path=html_path, mapped_points=len(points), missing_coordinates=len(missing))


def _build_points(
    solution: ExtractedSolution,
    commune_by_id: dict[str, Commune],
    config: OptimizerConfig,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    sessions_by_id = {session.id_session: session for session in solution.sessions}
    open_pivot_ids = {session.code_pivot for session in solution.sessions}
    points: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    for assignment in solution.assignments:
        commune = commune_by_id[assignment.code_commune]
        pivot = commune_by_id[assignment.code_pivot]
        session = sessions_by_id[assignment.id_session]
        reasons = _split_reasons(_assignment_alert_reasons(assignment, commune, pivot, config))
        payload = {
            "code_commune": assignment.code_commune,
            "nom_commune": assignment.nom_commune,
            "categorie": assignment.categorie,
            "territoire_EAR": assignment.territoire_EAR or "",
            "lat": commune.latitude,
            "lon": commune.longitude,
            "population": assignment.population,
            "logements": assignment.logements,
            "nombre_CC": assignment.nombre_CC,
            "id_session": assignment.id_session,
            "code_pivot": assignment.code_pivot,
            "nom_pivot": assignment.nom_pivot,
            "type_session": assignment.type_session,
            "rang_m": session.rang_m,
            "temps_trajet_minutes": assignment.temps_trajet_minutes,
            "is_pivot": assignment.code_commune in open_pivot_ids,
            "is_same_territory_as_pivot": _same_territory(commune, pivot),
            "is_travel_near_limit": _trajet_long(assignment.temps_trajet_minutes, config),
            "is_category_mismatch": assignment.categorie != assignment.type_session,
            "alert_level": _level(reasons),
            "alert_reasons": reasons,
            "motifs": _motifs(reasons),
        }
        if commune.latitude is None or commune.longitude is None:
            missing.append(payload)
        else:
            points.append(payload)
    return points, missing


def _build_points_from_export_rows(
    assignment_rows: list[dict[str, str]],
    session_rows: list[dict[str, str]],
    commune_by_id: dict[str, Commune],
    config: OptimizerConfig,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    sessions_by_id = {row["id_session"]: row for row in session_rows}
    open_pivot_ids = {row["code_pivot"] for row in session_rows}
    points: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    for row in assignment_rows:
        commune = commune_by_id[row["code_commune"]]
        pivot = commune_by_id[row["code_pivot"]]
        session = sessions_by_id.get(row["id_session"], {})
        reasons = _split_reasons(row.get("alert_reasons", ""))
        travel_time = _to_int(row.get("temps_trajet_minutes"))
        payload = {
            "code_commune": row["code_commune"],
            "nom_commune": row["nom_commune"],
            "categorie": row["categorie"],
            "territoire_EAR": row.get("territoire_EAR", ""),
            "lat": commune.latitude,
            "lon": commune.longitude,
            "population": _to_int(row.get("population")),
            "logements": _to_optional_int(row.get("logements")),
            "nombre_CC": _to_int(row.get("nombre_CC")),
            "id_session": row["id_session"],
            "code_pivot": row["code_pivot"],
            "nom_pivot": row["nom_pivot"],
            "type_session": row["type_session"],
            "rang_m": _to_int(session.get("rang_m")),
            "temps_trajet_minutes": travel_time,
            "is_pivot": row["code_commune"] in open_pivot_ids,
            "is_same_territory_as_pivot": _same_territory(commune, pivot),
            "is_travel_near_limit": _trajet_long(travel_time, config),
            "is_category_mismatch": row["categorie"] != row["type_session"],
            "alert_level": str(row.get("alert_level", "OK")).lower(),
            "alert_reasons": reasons,
            "motifs": _motifs(reasons),
        }
        if commune.latitude is None or commune.longitude is None:
            missing.append(payload)
        else:
            points.append(payload)
    return points, missing


def _coerce_session_rows(rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    coerced: list[dict[str, Any]] = []
    numeric_fields = {
        "rang_m",
        "nombre_communes",
        "nombre_CC",
        "capacite_Q",
        "places_restantes",
        "nombre_PC",
        "nombre_TPC",
        "nombre_CC_PC",
        "nombre_CC_TPC",
        "temps_trajet_min",
        "temps_trajet_max",
        "population_min",
        "population_max",
        "cout_eligibilite_pivot",
        "d_jm",
        "objectif_trajet_session",
        "objectif_eligibilite_session",
        "objectif_mixite_session",
    }
    float_fields = {"taux_remplissage", "temps_trajet_moyen", "temps_trajet_median", "population_moyenne", "population_mediane"}
    for row in rows:
        payload: dict[str, Any] = dict(row)
        for field in numeric_fields:
            payload[field] = _to_int(payload.get(field))
        for field in float_fields:
            payload[field] = _to_number(payload.get(field))
        coerced.append(payload)
    return coerced


def _build_validation_checks_from_statistics(global_stats: dict[str, Any]) -> list[dict[str, str]]:
    status = "ok" if global_stats.get("validation_status") == "OK" else "warning"
    return [{"name": name, "status": status, "label": label} for name, label in _libelles_controles(global_stats).items()]


def _libelles_controles(global_stats: dict[str, Any]) -> dict[str, str]:
    """Controles de ``validate_solution()``, dits avec les mots du metier."""

    g = global_stats
    return {
        "unique_assignment": "Chaque commune a une session, et une seule",
        "opening": "Aucune commune dans une session fermée",
        "capacity": f"De {g['L']} à {g['Q']} coordonnateurs par session",
        "budgets": f"Au plus {g['f']} sessions PC et {g['k']} sessions TPC",
        "pc_to_tpc_asymmetry": "Aucune commune PC dans une session TPC",
        "travel": f"Aucun trajet au-delà de {g['T']} min",
        "compatibility": "Aucune affectation interdite",
        "session_type": "Chaque session est soit PC, soit TPC",
        "imposed_places": "Lieux imposés respectés",
        "mixing": "Communes TPC des sessions PC recomptées",
        "objective": "Score du calcul recompté à l'identique",
    }


def _build_summary(
    session_rows: list[dict[str, Any]],
    affectations: list[dict[str, Any]],
    commune_by_id: dict[str, Commune],
    config: OptimizerConfig,
) -> list[dict[str, Any]]:
    def territoire(row: dict[str, Any]) -> str:
        return commune_by_id[row["code_pivot"]].territory_ear or ""

    # Meme ordre, donc memes numeros, que la feuille « Sessions » du classeur (``ear_campagne/classeur.py``).
    session_rows = sorted(session_rows, key=lambda row: (territoire(row), row["nom_pivot"], row["id_session"]))
    couleurs = _couleurs(session_rows, commune_by_id)
    membres: dict[str, list[dict[str, Any]]] = {}
    for affectation in affectations:
        membres.setdefault(affectation["id_session"], []).append(affectation)
    summary: list[dict[str, Any]] = []
    for numero, row in enumerate(session_rows, start=1):
        reasons = _split_reasons(str(row["alert_reasons"]))
        summary.append(
            {
                "id_session": row["id_session"],
                "numero": numero,
                "couleur": couleurs[row["id_session"]],
                "territoire_lieu": territoire(row),
                "trajet_moyen": mean_travel_per_cc(membres.get(row["id_session"], [])),
                "is_travel_near_limit": _trajet_long(row["temps_trajet_max"], config),
                "code_pivot": row["code_pivot"],
                "nom_pivot": row["nom_pivot"],
                "type_session": row["type_session"],
                "territoire_majoritaire": row["territoire_majoritaire"],
                "nombre_communes": row["nombre_communes"],
                "nombre_CC": row["nombre_CC"],
                "capacite_Q": row["capacite_Q"],
                "taux_remplissage": row["taux_remplissage"],
                "places_restantes": row["places_restantes"],
                "nombre_PC": row["nombre_PC"],
                "nombre_TPC": row["nombre_TPC"],
                "nombre_CC_PC": row["nombre_CC_PC"],
                "nombre_CC_TPC": row["nombre_CC_TPC"],
                "temps_trajet_min": row["temps_trajet_min"],
                "temps_trajet_moyen": row["temps_trajet_moyen"],
                "temps_trajet_median": row["temps_trajet_median"],
                "temps_trajet_max": row["temps_trajet_max"],
                "population_min": row["population_min"],
                "population_median": row["population_mediane"],
                "population_max": row["population_max"],
                "cout_eligibilite": row["cout_eligibilite_pivot"],
                "d_jm": row["d_jm"],
                "objectif_trajet_session": row["objectif_trajet_session"],
                "objectif_eligibilite_session": row["objectif_eligibilite_session"],
                "objectif_mixite_session": row["objectif_mixite_session"],
                "alert_level": str(row["alert_level"]).lower(),
                "alert_reasons": reasons,
                "motifs": _motifs(reasons),
            }
        )
    return summary


def _build_global_stats(
    statistics: dict[str, Any],
    affectations: list[dict[str, Any]],
    missing: list[dict[str, Any]],
    config: OptimizerConfig,
) -> dict[str, Any]:
    global_stats = dict(statistics)
    # Recalcule ici : les exports d'avant le 23/12/2026 n'ont pas cette cle.
    global_stats["temps_moyen_par_CC"] = mean_travel_per_cc(affectations)
    global_stats["communes_sans_coordonnees"] = len(missing)
    T = config.parameters.T
    global_stats["seuil_trajet_long"] = next((t for t in range(T) if _trajet_long(t, config)), T)
    return global_stats


def _build_validation_checks(
    validation_report: ValidationReport,
    global_stats: dict[str, Any],
) -> list[dict[str, str]]:
    labels = _libelles_controles(global_stats)
    return [{"name": name, "status": "ok", "label": labels.get(name, name)} for name in validation_report.checked_constraints]


def _motifs(reasons: list[str]) -> list[str]:
    return [MOTIFS.get(reason, reason) for reason in reasons]


def _trajet_long(minutes: int, config: OptimizerConfig) -> bool:
    return minutes / config.parameters.T >= config.exports["alerts"]["travel_close_ratio"]


def _couleurs(session_rows: list[dict[str, Any]], commune_by_id: dict[str, Commune]) -> dict[str, str]:
    """Couleur de chaque session ; deux lieux proches n'ont pas la meme (meme methode que ``web/app.js``).

    Coloration gloutonne du nord au sud : chaque session prend la couleur la moins employee
    parmi ses huit voisines les plus proches deja colorees.
    """

    voisins = 8
    places = {
        row["id_session"]: (commune.latitude, commune.longitude)
        for row in session_rows
        if (commune := commune_by_id[row["code_pivot"]]).latitude is not None and commune.longitude is not None
    }
    rangs: dict[str, int] = {}
    for session, (lat, lon) in sorted(places.items(), key=lambda item: (-item[1][0], item[1][1])):
        proches = sorted(
            rangs, key=lambda autre: (places[autre][0] - lat) ** 2 + ((places[autre][1] - lon) * 0.7) ** 2
        )[:voisins]
        penalites = [0] * len(COULEURS)
        for rang, autre in enumerate(proches):
            penalites[rangs[autre]] += voisins - rang
        rangs[session] = penalites.index(min(penalites))
    return {row["id_session"]: COULEURS[rangs.get(row["id_session"], 0)] for row in session_rows}


def _courbe(points: list[list[float]]) -> list[list[float]]:
    """Trace d'un massif : ses quelques points relies par une courbe douce (angles coupes trois fois)."""

    for _tour in range(3):
        lisse = [points[0]]
        for a, b in zip(points, points[1:]):
            lisse += [[round(a[k] + t * (b[k] - a[k]), 5) for k in (0, 1)] for t in (0.25, 0.75)]
        points = [*lisse, points[-1]]
    return points


def _render_html(
    global_stats: dict[str, Any],
    validation_checks: list[dict[str, Any]],
    points: list[dict[str, Any]],
    summary: list[dict[str, Any]],
    missing: list[dict[str, Any]],
) -> str:
    donnees = {
        "globalStats": global_stats,
        "validationChecks": validation_checks,
        "points": points,
        "summary": summary,
        "missingCoordinates": missing,
        "massifs": [_courbe(trace) for trace in MASSIFS.values()],
    }
    return GABARIT.replace("@@DONNEES@@", "\n".join(f"const {nom} = {_json(valeur)};" for nom, valeur in donnees.items()))


def _read_csv_dicts(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        raise MapExportError(f"Export introuvable pour la carte: {path}.")
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None:
            raise MapExportError(f"Export CSV vide ou sans en-tete: {path}.")
        return [dict(row) for row in reader]


def _read_json_dict(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise MapExportError(f"Statistiques JSON introuvables pour la carte: {path}.")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise MapExportError(f"Le fichier de statistiques doit contenir un objet JSON: {path}.")
    return payload


def _to_number(value: Any) -> float:
    if value is None or value == "":
        return 0.0
    return float(str(value).replace(",", "."))


def _to_int(value: Any) -> int:
    return int(round(_to_number(value)))


def _to_optional_int(value: Any) -> int | None:
    if value is None or str(value).strip() == "":
        return None
    return _to_int(value)


def _json(payload: Any) -> str:
    """JSON sans aucun « < » : un texte du fichier ne peut ni fermer la balise script ni en ouvrir une."""

    return json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c")


def _assignment_alert_reasons(
    assignment: Any,
    commune: Commune,
    pivot: Commune,
    config: OptimizerConfig,
) -> str:
    reasons: list[str] = []
    if not _same_territory(commune, pivot):
        reasons.append("commune affectee a un pivot d'un territoire different")
    if assignment.temps_trajet_minutes / config.parameters.T >= config.exports["alerts"]["travel_close_ratio"]:
        reasons.append("temps de trajet proche de T")
    if assignment.categorie != assignment.type_session:
        reasons.append("categorie commune differente du type de session")
    return "; ".join(reasons)


def _split_reasons(value: str) -> list[str]:
    return [reason for reason in value.split("; ") if reason]


def _same_territory(commune: Commune, pivot: Commune) -> bool:
    if not commune.territory_ear or not pivot.territory_ear:
        return False
    return commune.territory_ear == pivot.territory_ear


def _level(reasons: list[str]) -> str:
    return "warning" if reasons else "ok"


GABARIT = r"""<!doctype html>
<html lang="fr">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Carte des formations des coordonnateurs communaux</title>
  <style>
    :root { --bg:#f6f7f9; --panel:#ffffff; --ink:#1f2937; --muted:#4b5563; --line:#d1d5db; --ok:#0f766e; --warn:#b45309; --massif:#6b3410; }
    * { box-sizing:border-box; }
    [hidden] { display:none !important; }
    body { margin:0; font-family:Segoe UI, Arial, sans-serif; color:var(--ink); background:var(--bg); }
    header { display:grid; grid-template-columns:repeat(7, minmax(110px,1fr)); gap:8px; padding:10px; background:#0f417a; color:#fff; }
    .kpi { padding:8px; border:1px solid #4a6f9c; border-radius:6px; min-height:58px; }
    .kpi span { display:block; font-size:12px; color:#dbe6f3; }
    .kpi strong { font-size:16px; }
    main { display:grid; grid-template-columns:280px minmax(0,1fr); min-height:calc(100vh - 80px); align-items:start; }
    aside { background:var(--panel); border-right:1px solid var(--line); padding:12px; overflow:auto; }
    section { padding:10px; min-width:0; }
    aside label { display:block; font-size:12px; margin-top:8px; color:var(--muted); }
    select, button { width:100%; padding:7px; border:1px solid var(--line); border-radius:6px; background:#fff; color:var(--ink); }
    button { cursor:pointer; margin-top:8px; }
    aside label.check { display:flex; gap:8px; align-items:center; font-size:13px; color:var(--ink); }
    .check input { width:auto; }
    #mapWrap { position:relative; height:78vh; min-height:680px; border:1px solid var(--line); background:#eef2f7; overflow:hidden; border-radius:8px; cursor:grab; user-select:none; }
    #tileLayer, #svgLayer { position:absolute; inset:0; }
    #tileLayer { z-index:1; }
    #tileLayer img { position:absolute; width:256px; height:256px; opacity:.82; }
    #svgLayer { width:100%; height:100%; z-index:2; overflow:visible; }
    #svgLayer [data-code] { cursor:pointer; }
    .mapControls { position:absolute; right:10px; top:10px; width:88px; z-index:5; }
    .mapControls button { margin:0 0 6px 0; }
    #mapSource { position:absolute; right:0; bottom:0; z-index:5; background:rgba(255,255,255,.85); padding:2px 6px; font-size:11px; }
    #tileFallback { position:absolute; left:10px; bottom:10px; z-index:6; display:none; max-width:420px; }
    .notice { background:#fff7ed; border:1px solid #fed7aa; padding:8px; border-radius:6px; margin:8px 0; }
    .tooltip { position:absolute; display:none; pointer-events:none; background:#111827; color:#fff; padding:8px; border-radius:6px; font-size:12px; width:max-content; max-width:280px; z-index:10; }
    .detail { background:var(--panel); border:1px solid var(--line); border-radius:8px; padding:10px; margin-top:10px; }
    .legend { background:#fff; border:1px solid var(--line); border-radius:8px; padding:8px 10px; margin-top:12px; font-size:12px; }
    .legend summary { cursor:pointer; font-weight:600; }
    .legend ul { list-style:none; padding:0; margin:8px 0 0; display:grid; gap:7px; }
    .legend li { display:grid; grid-template-columns:26px 1fr; gap:8px; align-items:center; }
    .legend .point { width:10px; height:10px; border-radius:50%; justify-self:center; background:#1f77b4; }
    .legend .lieu { width:18px; height:18px; border:2px solid #1d1d1f; }
    .legend .double { background:radial-gradient(circle, #d62728 0 4px, #1f77b4 4.5px); }
    .legend .trait { width:24px; height:0; border-top:2px solid #1f77b4; }
    .legend .long { border-top-width:5px; }
    .legend .massif { border-top:8px solid var(--massif); border-radius:4px; }
    #checks div { font-size:13px; margin-top:6px; }
    .tables { display:grid; grid-template-columns:1fr; gap:12px; margin-top:12px; }
    table { width:100%; border-collapse:collapse; background:#fff; font-size:12px; }
    th, td { border:1px solid var(--line); padding:6px; text-align:left; }
    th { background:#f3f4f6; cursor:pointer; }
    tbody tr[data-session] { cursor:pointer; }
    tbody tr[data-session]:hover { background:#e8eef6; }
    .pastille { display:inline-block; width:10px; height:10px; border-radius:50%; margin-right:6px; }
    .charts { display:grid; grid-template-columns:repeat(3, minmax(220px,1fr)); gap:10px; margin-top:12px; }
    .chart { background:#fff; border:1px solid var(--line); border-radius:8px; padding:10px; }
    .chart h3 { margin:0 0 8px; font-size:14px; }
    .bar { display:flex; align-items:center; gap:6px; margin:4px 0; font-size:12px; }
    .bar span:first-child { width:130px; flex:none; }
    .bar i { display:block; height:10px; background:#0f417a; min-width:2px; }
    .ok { color:var(--ok); } .warning { color:var(--warn); }
    @media (max-width: 900px) { header { grid-template-columns:repeat(2,1fr); } main { grid-template-columns:1fr; } aside { border-right:none; border-bottom:1px solid var(--line); } .charts { grid-template-columns:1fr; } }
  </style>
</head>
<body>
<script>
@@DONNEES@@
</script>
<header id="kpis"></header>
<main>
  <aside>
    <h2>Filtres</h2>
    <label>Territoire EAR<select id="territoryFilter"></select></label>
    <label>Type de session<select id="sessionTypeFilter"><option value="">Toutes</option><option>PC</option><option>TPC</option></select></label>
    <label>Catégorie de la commune<select id="categoryFilter"><option value="">Toutes</option><option>PC</option><option>TPC</option></select></label>
    <label>Trajet<select id="travelFilter"><option value="">Tous</option><option value="long">Trajets longs seulement</option></select></label>
    <label class="check"><input id="pivotOnly" type="checkbox"><span>Afficher seulement les lieux de formation</span></label>
    <label class="check"><input id="showLinks" type="checkbox" checked><span>Relier chaque commune à son lieu de formation</span></label>
    <label class="check"><input id="showMassifs" type="checkbox" checked><span>Afficher les grands massifs</span></label>
    <label class="check"><input id="selectedOnly" type="checkbox"><span>Afficher seulement la session sélectionnée (cliquer sur une commune ou une ligne du tableau)</span></label>
    <button id="resetFilters">Réinitialiser les filtres</button>
    <details class="legend" open>
      <summary>Légende</summary>
      <ul>
        <li><span class="point"></span><span>Commune, de la couleur de sa session. Deux sessions éloignées peuvent avoir la même couleur.</span></li>
        <li><span class="point lieu"></span><span>Lieu de formation.</span></li>
        <li id="legendDouble"><span class="point lieu double"></span><span>Lieu qui accueille deux sessions.</span></li>
        <li><span class="trait"></span><span>Lien vers le lieu de formation.</span></li>
        <li><span class="trait long"></span><span id="legendLong"></span></li>
        <li><span class="trait massif"></span><span>Grands massifs (tracé schématique, sans effet sur le calcul).</span></li>
      </ul>
    </details>
    <h3>Règles contrôlées</h3>
    <div id="checks"></div>
    <h3>Communes sans coordonnées</h3>
    <div id="missing"></div>
  </aside>
  <section>
    <div id="mapWrap">
      <div id="tileLayer"></div>
      <svg id="svgLayer" role="img" aria-label="Carte des communes et de leur lieu de formation. Le détail par commune est dans le tableau sous la carte."></svg>
      <div class="mapControls"><button id="zoomIn" aria-label="Agrandir">+</button><button id="zoomOut" aria-label="Réduire">−</button><button id="resetMap">Recentrer</button></div>
      <div id="mapSource">Fond : © IGN</div>
      <div id="tileFallback" class="notice">Fond de carte non chargé. Vérifier l’accès réseau à data.geopf.fr.</div>
      <div id="tooltip" class="tooltip"></div>
    </div>
    <div id="noCoords"></div>
    <div id="detail" class="detail">Cliquez sur une commune ou une session pour afficher le détail.</div>
    <div class="charts" id="charts"></div>
    <div class="tables">
      <div><h3>Sessions</h3><table id="sessionTable"></table></div>
      <div><h3>Communes</h3><table id="communeTable"></table></div>
    </div>
  </section>
</main>
<script>
const $ = id => document.getElementById(id);
const TILE_SIZE = 256, MIN_ZOOM = 2, MAX_ZOOM = 18;
const wrap = $('mapWrap'), tileLayer = $('tileLayer'), svg = $('svgLayer'), tip = $('tooltip');
const state = { zoom:null, center:null, selectedSession:null, drag:null, moved:false, tileErrors:0, tileLoaded:0 };
const sessionById = new Map(summary.map(s => [s.id_session, s]));
const pointByCode = new Map(points.map(p => [p.code_commune, p]));
const sessionsByPlace = new Map();
summary.forEach(s => sessionsByPlace.set(s.code_pivot, [...(sessionsByPlace.get(s.code_pivot) || []), s]));

/** Toute donnée du fichier passe par ici avant d'entrer dans la page. */
function esc(value) { return String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
function fr(value) { return Number(value).toLocaleString('fr-FR'); }
function sessionName(s) { return `n° ${s.numero} ${s.nom_pivot}`; }

function kpi(label, value) { return `<div class="kpi"><span>${esc(label)}</span><strong>${esc(value)}</strong></div>`; }
$('kpis').innerHTML = [
  kpi('Communes réparties', `${globalStats.nombre_communes_affectees} sur ${globalStats.nombre_communes}`),
  kpi('Coordonnateurs à former', fr(globalStats.nombre_CC)),
  kpi('Sessions', `${globalStats.sessions_ouvertes} (${globalStats.B} au plus)`),
  kpi('Sessions PC', `${globalStats.sessions_PC} (${globalStats.f} au plus)`),
  kpi('Sessions TPC', `${globalStats.sessions_TPC} (${globalStats.k} au plus)`),
  kpi("Trajet moyen d'un coordonnateur", `${fr(globalStats.temps_moyen_par_CC)} min`),
  kpi('Trajet le plus long', `${fr(globalStats.temps_max_global)} min`)
].join('');
$('legendLong').textContent = `Trait épais : trajet long (${globalStats.seuil_trajet_long} min ou plus, pour ${globalStats.T} min au plus).`;
$('legendDouble').hidden = ![...sessionsByPlace.values()].some(list => list.length > 1);

const SELECTS = ['territoryFilter','sessionTypeFilter','categoryFilter','travelFilter'];
const CHECKBOXES = { pivotOnly:false, showLinks:true, showMassifs:true, selectedOnly:false };
function setupFilters() {
  const territories = [...new Set(points.map(p => p.territoire_EAR).filter(Boolean))].sort();
  $('territoryFilter').innerHTML = '<option value="">Tous</option>' + territories.map(t => `<option value="${esc(t)}">${esc(t)}</option>`).join('');
  [...SELECTS, ...Object.keys(CHECKBOXES)].forEach(id => $(id).addEventListener('change', render));
  $('resetFilters').onclick = () => {
    SELECTS.forEach(id => $(id).value = '');
    Object.entries(CHECKBOXES).forEach(([id, checked]) => $(id).checked = checked);
    state.selectedSession = null;
    render();
  };
}
function filteredPoints() {
  const territory = $('territoryFilter').value, type = $('sessionTypeFilter').value, cat = $('categoryFilter').value;
  const longOnly = $('travelFilter').value === 'long', pivotsOnly = $('pivotOnly').checked, selectedOnly = $('selectedOnly').checked;
  return points.filter(p => {
    if (territory && p.territoire_EAR !== territory) return false;
    if (type && p.type_session !== type) return false;
    if (cat && p.categorie !== cat) return false;
    if (longOnly && !p.is_travel_near_limit) return false;
    if (pivotsOnly && p.is_pivot !== true) return false;
    if (selectedOnly && state.selectedSession && p.id_session !== state.selectedSession) return false;
    return true;
  });
}

// ---------------------------------------------------------------- projection
function lonLatToWorld(lon, lat, zoom) {
  const scale = TILE_SIZE * Math.pow(2, zoom);
  const clampedLat = Math.max(-85.05112878, Math.min(85.05112878, Number(lat)));
  const sinLat = Math.sin(clampedLat * Math.PI / 180);
  return { x: (Number(lon) + 180) / 360 * scale, y: (0.5 - Math.log((1 + sinLat) / (1 - sinLat)) / (4 * Math.PI)) * scale };
}
function worldToLonLat(x, y, zoom) {
  const scale = TILE_SIZE * Math.pow(2, zoom);
  return { lon: x / scale * 360 - 180, lat: Math.atan(Math.sinh(Math.PI * (1 - 2 * y / scale))) * 180 / Math.PI };
}
function project(lon, lat) {
  const world = lonLatToWorld(lon, lat, state.zoom), center = lonLatToWorld(state.center.lon, state.center.lat, state.zoom);
  return { x: world.x - center.x + wrap.clientWidth / 2, y: world.y - center.y + wrap.clientHeight / 2 };
}
function initialView() {
  const lons = points.map(p => p.lon), lats = points.map(p => p.lat);
  const west = Math.min(...lons), east = Math.max(...lons), south = Math.min(...lats), north = Math.max(...lats);
  const w = Math.max(1, wrap.clientWidth - 72), h = Math.max(1, wrap.clientHeight - 72);
  state.zoom = MIN_ZOOM;
  for (let z = 13; z >= MIN_ZOOM; z--) {
    const nw = lonLatToWorld(west, north, z), se = lonLatToWorld(east, south, z);
    if (se.x - nw.x <= w && se.y - nw.y <= h) { state.zoom = z; break; }
  }
  const nw = lonLatToWorld(west, north, state.zoom), se = lonLatToWorld(east, south, state.zoom);
  state.center = worldToLonLat((nw.x + se.x) / 2, (nw.y + se.y) / 2, state.zoom);
}

// -------------------------------------------------------------------- dessin
function wmtsUrl(z, x, y) {
  return `https://data.geopf.fr/wmts?SERVICE=WMTS&VERSION=1.0.0&REQUEST=GetTile&LAYER=GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2&STYLE=normal&FORMAT=image/png&TILEMATRIXSET=PM&TILEMATRIX=${z}&TILEROW=${y}&TILECOL=${x}`;
}
function updateTileFallback() {
  $('tileFallback').style.display = state.tileErrors > 0 && state.tileLoaded === 0 ? 'block' : 'none';
}
function drawTiles() {
  tileLayer.innerHTML = '';
  state.tileErrors = state.tileLoaded = 0;
  const z = state.zoom, count = Math.pow(2, z), center = lonLatToWorld(state.center.lon, state.center.lat, z);
  const left = center.x - wrap.clientWidth / 2, top = center.y - wrap.clientHeight / 2;
  // Une tuile de marge de chaque côté : le fond suit la souris pendant le déplacement.
  const x0 = Math.floor(left / TILE_SIZE) - 1, x1 = Math.floor((left + wrap.clientWidth) / TILE_SIZE) + 1;
  const y0 = Math.max(0, Math.floor(top / TILE_SIZE) - 1), y1 = Math.min(count - 1, Math.floor((top + wrap.clientHeight) / TILE_SIZE) + 1);
  for (let ty = y0; ty <= y1; ty++) for (let tx = x0; tx <= x1; tx++) {
    const img = document.createElement('img');
    img.alt = ''; img.decoding = 'async'; img.draggable = false;
    img.style.left = `${tx * TILE_SIZE - left}px`;
    img.style.top = `${ty * TILE_SIZE - top}px`;
    img.onerror = () => { state.tileErrors += 1; updateTileFallback(); };
    img.onload = () => { state.tileLoaded += 1; updateTileFallback(); };
    img.src = wmtsUrl(z, ((tx % count) + count) % count, ty);
    tileLayer.appendChild(img);
  }
  updateTileFallback();
}
function drawPoints(data) {
  const shapes = [], pivotsOnly = $('pivotOnly').checked;
  if ($('showMassifs').checked) massifs.forEach(trace => {
    const path = trace.map(([lat, lon]) => { const c = project(lon, lat); return `${c.x.toFixed(1)},${c.y.toFixed(1)}`; }).join(' ');
    shapes.push(`<polyline class="massif" points="${path}" fill="none" stroke="#6b3410" stroke-width="8" stroke-opacity=".85" stroke-linecap="round" stroke-linejoin="round" pointer-events="none"/>`);
  });
  if ($('showLinks').checked && !pivotsOnly) data.forEach(p => {
    const place = pointByCode.get(p.code_pivot);
    if (!place || place === p) return;
    const a = project(p.lon, p.lat), b = project(place.lon, place.lat), long = p.is_travel_near_limit;
    shapes.push(`<line class="lien${long ? ' long' : ''}" x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}" stroke="${sessionById.get(p.id_session).couleur}" stroke-width="${long ? 5 : 2}" opacity="${long ? .95 : .8}" data-code="${esc(p.code_commune)}"/>`);
  });
  // Lieux des sessions affichées, même si la commune d'accueil est écartée par un filtre.
  const places = new Set(data.filter(p => p.is_pivot).map(p => p.code_commune));
  data.forEach(p => places.add(p.code_pivot));
  data.forEach(p => {
    if (places.has(p.code_commune)) return;
    const c = project(p.lon, p.lat);
    shapes.push(`<circle class="commune" cx="${c.x}" cy="${c.y}" r="4" fill="${sessionById.get(p.id_session).couleur}" stroke="#fff" stroke-width="1" data-code="${esc(p.code_commune)}"/>`);
  });
  places.forEach(code => {
    const place = pointByCode.get(code);
    if (!place) return;
    const c = project(place.lon, place.lat), [first, second] = sessionsByPlace.get(code);
    shapes.push(`<circle class="lieu" cx="${c.x}" cy="${c.y}" r="8" fill="${first.couleur}" stroke="#1d1d1f" stroke-width="2" data-code="${esc(code)}"/>`);
    if (second) shapes.push(`<circle cx="${c.x}" cy="${c.y}" r="4" fill="${second.couleur}" pointer-events="none"/>`);
  });
  svg.innerHTML = shapes.join('');
}
function drawMap(data) {
  if (!points.length) return;
  if (state.zoom === null) initialView();
  tileLayer.style.transform = svg.style.transform = '';
  drawTiles();
  drawPoints(data);
}
function render() {
  const data = filteredPoints();
  $('noCoords').innerHTML = !points.length ? '<div class="notice">Aucune commune n’a de coordonnées : la carte ne peut pas être dessinée.</div>'
    : missingCoordinates.length ? `<div class="notice">${missingCoordinates.length} commune(s) sans coordonnées, absente(s) de la carte.</div>` : '';
  drawMap(data);
  renderTables(data);
}

// ------------------------------------------------------- infobulle et détail
function tipHtml(p) {
  const s = sessionById.get(p.id_session), hosted = sessionsByPlace.get(p.code_commune) || [];
  return `<b>${esc(p.nom_commune)}</b> (${esc(p.categorie)})<br>Code : ${esc(p.code_commune)}<br>Territoire : ${esc(p.territoire_EAR)}<br>Population : ${fr(p.population)}<br>Coordonnateurs : ${p.nombre_CC}`
    + `<br>Formation : session ${esc(sessionName(s))} (${esc(p.type_session)}), à ${p.temps_trajet_minutes} min`
    + hosted.map(h => `<br><b>Accueille la session n° ${h.numero}</b> (${esc(h.type_session)}, ${h.nombre_CC} coordonnateurs)`).join('')
    + (p.motifs.length ? `<br>À noter : ${esc(p.motifs.join(' ; '))}` : '');
}
function showTip(e, p) {
  const box = wrap.getBoundingClientRect();
  tip.innerHTML = tipHtml(p);
  tip.style.display = 'block';
  tip.style.left = `${Math.max(0, Math.min(e.clientX - box.left + 15, box.width - tip.offsetWidth - 5))}px`;
  tip.style.top = `${Math.max(0, Math.min(e.clientY - box.top + 15, box.height - tip.offsetHeight - 5))}px`;
}
function hideTip() { tip.style.display = 'none'; }
function selectSession(id, p) {
  const s = sessionById.get(id), members = [...points, ...missingCoordinates].filter(x => x.id_session === id);
  state.selectedSession = id;
  $('detail').innerHTML = (p ? `<h3>${esc(p.nom_commune)}</h3><p>En formation à ${esc(p.nom_pivot)}, à ${p.temps_trajet_minutes} min.</p>` : '')
    + `<h3>Session ${esc(sessionName(s))} (${esc(s.type_session)})</h3><p>${s.nombre_communes} communes, ${s.nombre_CC} coordonnateurs, ${s.places_restantes} place(s) libre(s). Trajet moyen d'un coordonnateur : ${fr(s.trajet_moyen)} min ; le plus long : ${s.temps_trajet_max} min.</p>`
    + `<p><b>Communes :</b> ${esc(members.map(x => x.nom_commune).join(', '))}</p>`
    + (s.motifs.length ? `<p><b>À noter :</b> ${esc(s.motifs.join(' ; '))}</p>` : '');
  if ($('selectedOnly').checked) render();
}
const pointUnder = e => { const shape = e.target.closest('[data-code]'); return shape && pointByCode.get(shape.dataset.code); };
svg.addEventListener('mousemove', e => { const p = !state.drag && pointUnder(e); if (p) showTip(e, p); else hideTip(); });
svg.addEventListener('mouseleave', hideTip);
svg.addEventListener('click', e => { const p = !state.moved && pointUnder(e); if (p) selectSession(p.id_session, p); });

// ------------------------------------------------------ tableaux et graphiques
function renderChecks() {
  $('checks').innerHTML = validationChecks.map(c => `<div class="${esc(c.status)}">${c.status === 'ok' ? '✓' : 'À vérifier :'} ${esc(c.label)}</div>`).join('');
  $('missing').innerHTML = missingCoordinates.length ? missingCoordinates.map(p => `<div>${esc(p.nom_commune)} (${esc(p.code_commune)})</div>`).join('') : 'Aucune.';
}
function renderTables(data) {
  writeTable('sessionTable', ['N°','Lieu de formation','Session pour','Territoire du lieu','Communes','Coordonnateurs','Places libres','Trajet moyen (min)','Trajet le plus long (min)','À vérifier'],
    summary.map(s => ({ session:s.id_session, couleur:s.couleur, cells:[s.numero, s.nom_pivot, s.type_session, s.territoire_lieu, s.nombre_communes, s.nombre_CC, s.places_restantes, s.trajet_moyen, s.temps_trajet_max, s.is_travel_near_limit ? 'Trajet long' : ''] })));
  writeTable('communeTable', ['Commune','Code','Catégorie','Territoire','Population','Coordonnateurs','Session n°','Lieu de formation','Trajet (min)','À vérifier'],
    data.map(p => ({ cells:[p.nom_commune, p.code_commune, p.categorie, p.territoire_EAR, p.population, p.nombre_CC, sessionById.get(p.id_session).numero, p.nom_pivot, p.temps_trajet_minutes, p.is_travel_near_limit ? 'Trajet long' : ''] })));
}
function writeTable(id, headers, rows) {
  const table = $(id), cell = v => esc(typeof v === 'number' ? fr(v) : v);
  table.innerHTML = '<thead><tr>' + headers.map(h => `<th>${esc(h)}</th>`).join('') + '</tr></thead><tbody>' + rows.map(r =>
    `<tr${r.session ? ` data-session="${esc(r.session)}"` : ''}>` + r.cells.map((v, i) => `<td>${r.couleur && i === 1 ? `<span class="pastille" style="background:${r.couleur}"></span>` : ''}${cell(v)}</td>`).join('') + '</tr>').join('') + '</tbody>';
  table.querySelectorAll('th').forEach((th, i) => th.onclick = () => {
    rows.sort((a, b) => typeof a.cells[i] === 'number' ? a.cells[i] - b.cells[i] : String(a.cells[i]).localeCompare(String(b.cells[i]), 'fr', { numeric:true }));
    writeTable(id, headers, rows);
  });
  table.querySelectorAll('tr[data-session]').forEach(tr => tr.onclick = () => selectSession(tr.dataset.session));
}
function bars(rows, unit = '') {
  const max = Math.max(1, ...rows.map(r => r[1]));
  return rows.map(([label, value]) => `<div class="bar"><span>${esc(label)}</span><i style="width:${Math.max(2, value / max * 120)}px"></i><span>${fr(value)}${unit}</span></div>`).join('');
}
function countBars(labels) { const c = new Map(); labels.forEach(l => c.set(l, (c.get(l) || 0) + 1)); return bars([...c].sort((a, b) => b[1] - a[1])); }
function histogram(values, step, unit, cap = Infinity) {
  const c = new Map();
  values.forEach(v => { const k = Math.min(Math.floor(v / step) * step, cap - step); c.set(k, (c.get(k) || 0) + 1); });
  return bars([...c].sort((a, b) => a[0] - b[0]).map(([k, n]) => [`${k} à ${k + step === cap ? cap : k + step - 1} ${unit}`, n]));
}
function renderCharts() {
  const filling = s => Math.round(100 * s.nombre_CC / s.capacite_Q), top = (list, value) => [...list].sort((a, b) => value(b) - value(a)).slice(0, 10);
  $('charts').innerHTML = [
    ['Communes selon leur trajet', histogram([...points, ...missingCoordinates].map(p => p.temps_trajet_minutes), 10, 'min')],
    ['Sessions selon leur remplissage', histogram(summary.map(filling), 20, '%', 100)],
    ['Sessions par territoire du lieu', countBars(summary.map(s => s.territoire_lieu || 'Non renseigné'))],
    ['Les 10 sessions au trajet le plus long', bars(top(summary, s => s.temps_trajet_max).map(s => [sessionName(s), s.temps_trajet_max]), ' min')],
    ['Les 10 sessions les moins remplies', bars(top(summary, s => -filling(s)).map(s => [sessionName(s), filling(s)]), ' %')]
  ].map(([title, body]) => `<div class="chart"><h3>${title}</h3>${body}</div>`).join('');
}

// -------------------------------------------------------- zoom et déplacement
function zoomBy(step) { if (!points.length) return; state.zoom = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, state.zoom + step)); drawMap(filteredPoints()); }
$('zoomIn').onclick = () => zoomBy(1);
$('zoomOut').onclick = () => zoomBy(-1);
$('resetMap').onclick = () => { state.zoom = null; drawMap(filteredPoints()); };
wrap.addEventListener('mousedown', e => {
  state.moved = false;
  if (e.button === 0 && points.length && !e.target.closest('.mapControls')) state.drag = { x:e.clientX, y:e.clientY };
});
// Pendant le déplacement, les calques glissent d'un bloc ; la carte n'est redessinée qu'au relâchement.
window.addEventListener('mousemove', e => {
  if (!state.drag) return;
  const dx = e.clientX - state.drag.x, dy = e.clientY - state.drag.y;
  if (!state.moved && Math.hypot(dx, dy) < 4) return;
  state.moved = true;
  hideTip();
  tileLayer.style.transform = svg.style.transform = `translate(${dx}px, ${dy}px)`;
});
window.addEventListener('mouseup', e => {
  const drag = state.drag;
  state.drag = null;
  if (!drag || !state.moved) return;
  const center = lonLatToWorld(state.center.lon, state.center.lat, state.zoom);
  state.center = worldToLonLat(center.x - (e.clientX - drag.x), center.y - (e.clientY - drag.y), state.zoom);
  drawMap(filteredPoints());
});
window.addEventListener('resize', () => drawMap(filteredPoints()));
setupFilters(); renderChecks(); render(); renderCharts();
</script>
</body>
</html>
"""
