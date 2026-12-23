from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path

from cc_formation_optimizer.config import load_config
from cc_formation_optimizer.data_loading import load_communes, load_compatibilities, load_travel_times
from cc_formation_optimizer.map_export import COULEURS, MASSIFS, MOTIFS, _couleurs, export_solution_map
from cc_formation_optimizer.model_builder import build_model
from cc_formation_optimizer.parameters import build_derived_parameters
from cc_formation_optimizer.solution_extractor import extract_solution
from cc_formation_optimizer.solver import solve_model
from cc_formation_optimizer.validation import validate_solution


FIXTURES = Path(__file__).parent / "fixtures"
RACINE = Path(__file__).resolve().parents[3]


def test_map_export_creates_html_with_embedded_data(tmp_path: Path) -> None:
    config, bundle, solution, report, communes = _valid_solution_with_coordinates()

    result = export_solution_map(solution, report, bundle, config, communes, tmp_path)
    html = result.html_path.read_text(encoding="utf-8")

    assert result.html_path.exists()
    assert result.mapped_points == 2
    assert "const globalStats =" in html
    assert "const validationChecks =" in html
    assert "const points =" in html
    assert "const summary =" in html
    assert "Commune PC" in html
    assert "Commune TPC" in html
    assert "Légende" in html
    assert "height:78vh" in html
    assert "https://data.geopf.fr/wmts" in html
    assert "SERVICE=WMTS" in html
    assert "TILEMATRIX=${z}" in html
    assert "TILEROW=${y}" in html
    assert "TILECOL=${x}" in html
    assert "Fond : © IGN" in html
    assert "Fond de carte non chargé. Vérifier l’accès réseau à data.geopf.fr." in html
    assert "@@" not in html


def test_map_speaks_the_words_of_the_survey_team(tmp_path: Path) -> None:
    config, bundle, solution, report, communes = _valid_solution_with_coordinates()

    html = export_solution_map(solution, report, bundle, config, communes, tmp_path).html_path.read_text(encoding="utf-8")
    page = re.sub(r"<(script|style)>.*?</\1>", "", html, flags=re.DOTALL)
    checks = _extract_js_payload(html, "validationChecks")

    assert "Afficher seulement les lieux de formation" in page
    assert "Relier chaque commune à son lieu de formation" in page
    for word in ("ivot</", "Warning", "warning", "Error", "Solveur", "Objectif", "Debug", "Reset", "Controle"):
        assert word not in page
    assert [check["name"] for check in checks] == list(report.checked_constraints)
    assert all(check["label"] != check["name"] for check in checks)
    reasons = {reason for item in _extract_js_payload(html, "points") + _extract_js_payload(html, "summary") for reason in item["alert_reasons"]}
    assert reasons and reasons <= set(MOTIFS)


def test_only_long_travels_are_flagged(tmp_path: Path) -> None:
    config, bundle, solution, report, communes = _valid_solution_with_coordinates()
    longest = max(a.temps_trajet_minutes for a in solution.assignments)
    assert longest > 0

    def flags(limit: int) -> tuple[list[bool], list[bool], int]:
        parameters = replace(config.parameters, T=limit)
        html = export_solution_map(solution, report, bundle, replace(config, parameters=parameters), communes, tmp_path).html_path.read_text(encoding="utf-8")
        points, summary = _extract_js_payload(html, "points"), _extract_js_payload(html, "summary")
        assert any(point["alert_level"] == "warning" for point in points)  # autres motifs : gardes, non signales
        return ([p["is_travel_near_limit"] for p in points], [s["is_travel_near_limit"] for s in summary],
                _extract_js_payload(html, "globalStats")["seuil_trajet_long"])

    points, sessions, threshold = flags(longest * 10)
    assert not any(points) and not any(sessions) and threshold == longest * 9
    points, sessions, _threshold = flags(longest)
    assert any(points) and any(sessions)


def test_links_and_massifs_are_shown_by_default_with_the_style_of_the_web_page(tmp_path: Path) -> None:
    config, bundle, solution, report, communes = _valid_solution_with_coordinates()

    html = export_solution_map(solution, report, bundle, config, communes, tmp_path).html_path.read_text(encoding="utf-8")

    assert '<input id="showLinks" type="checkbox" checked>' in html
    assert '<input id="showMassifs" type="checkbox" checked>' in html
    assert 'stroke="#6b3410" stroke-width="8"' in html
    assert json.loads((RACINE / "web" / "donnees" / "massifs.json").read_text(encoding="utf-8")) == MASSIFS
    traces = _extract_js_payload(html, "massifs")
    assert len(traces) == 13
    assert [trace[0] for trace in traces] == [points[0] for points in MASSIFS.values()]


def test_file_texts_cannot_inject_code_in_the_map(tmp_path: Path) -> None:
    config, bundle, solution, report, communes = _valid_solution_with_coordinates()
    attack = "</script><img src=x onerror=alert(1)>"
    communes = [replace(commune, territory_ear=attack) for commune in communes]
    solution = replace(solution, assignments=tuple(replace(a, territoire_EAR=attack) for a in solution.assignments))

    html = export_solution_map(solution, report, bundle, config, communes, tmp_path).html_path.read_text(encoding="utf-8")

    assert "<img src=x" not in html
    assert _extract_js_payload(html, "points")[0]["territoire_EAR"] == attack
    # Dans la page, tout texte du fichier passe par esc() avant innerHTML.
    for raw in ("${p.nom_commune}", "${p.nom_pivot}", "${p.territoire_EAR}", "${p.code_commune}", "${t}", "${v}"):
        assert raw not in html


def test_neighbour_sessions_have_different_colours() -> None:
    config = load_config(FIXTURES / "config_minimal.yaml")
    model = load_communes(config)[0]
    communes = {f"{i}": replace(model, commune_id=f"{i}", latitude=45 + i / 10, longitude=5.0) for i in range(12)}
    rows = [{"id_session": f"{code}_1", "code_pivot": code} for code in communes]

    colours = _couleurs(rows, communes)

    assert len(colours) == 12
    assert all(colours[f"{i}_1"] != colours[f"{i + 1}_1"] for i in range(11))


def test_no_session_colour_looks_like_the_massifs() -> None:
    def rgb(couleur: str) -> list[int]:
        return [int(couleur[i : i + 2], 16) for i in (1, 3, 5)]

    page = (RACINE / "web" / "app.js").read_text(encoding="utf-8")
    palette = re.search(r"const COULEURS = (\[[^\]]*\])", page).group(1)
    massif = re.search(r'const MASSIF = "(#\w{6})"', page).group(1)

    assert tuple(json.loads(palette)) == COULEURS
    for couleur in COULEURS:
        ecart = sum((a - b) ** 2 for a, b in zip(rgb(couleur), rgb(massif), strict=True)) ** 0.5
        assert ecart > 100, f"{couleur} se confond avec les massifs ({massif})"


def test_map_export_documents_missing_coordinates(tmp_path: Path, valid_solution_bundle) -> None:
    _config_path, config, bundle, solution, report, communes_without_coordinates = valid_solution_bundle

    result = export_solution_map(solution, report, bundle, config, communes_without_coordinates, tmp_path)
    html = result.html_path.read_text(encoding="utf-8")

    assert result.mapped_points == 0
    assert result.missing_coordinates == 2
    assert "la carte ne peut pas être dessinée" in html
    assert '"communes_sans_coordonnees": 2' in html


def test_map_export_embeds_numeric_non_inverted_coordinates_and_bounds(tmp_path: Path) -> None:
    config, bundle, solution, report, communes = _valid_solution_with_coordinates()

    result = export_solution_map(solution, report, bundle, config, communes, tmp_path)
    html = result.html_path.read_text(encoding="utf-8")
    points = _extract_js_payload(html, "points")

    assert points
    assert all(isinstance(point["lat"], float) for point in points)
    assert all(isinstance(point["lon"], float) for point in points)
    assert {point["lat"] for point in points} == {45.76, 45.85}
    assert {point["lon"] for point in points} == {4.84, 4.9}
    assert min(point["lat"] for point in points) == 45.76
    assert max(point["lat"] for point in points) == 45.85
    assert min(point["lon"] for point in points) == 4.84
    assert max(point["lon"] for point in points) == 4.9


def test_map_export_keeps_points_available_when_tiles_fail(tmp_path: Path) -> None:
    config, bundle, solution, report, communes = _valid_solution_with_coordinates()

    result = export_solution_map(solution, report, bundle, config, communes, tmp_path)
    html = result.html_path.read_text(encoding="utf-8")

    assert "img.onerror" in html
    assert "updateTileFallback" in html
    assert "drawPoints(data)" in html
    assert "const points =" in html


def test_map_export_pivots_only_filter_uses_boolean_pivot_flag(tmp_path: Path) -> None:
    config, bundle, solution, report, communes = _valid_solution_with_coordinates()

    result = export_solution_map(solution, report, bundle, config, communes, tmp_path)
    html = result.html_path.read_text(encoding="utf-8")
    points = _extract_js_payload(html, "points")

    assert any(point["is_pivot"] is True for point in points)
    assert any(point["is_pivot"] is False for point in points)
    assert all(isinstance(point["is_pivot"], bool) for point in points)
    assert '"is_pivot": true' in html
    assert '"is_pivot": "true"' not in html
    assert '"is_pivot": 1' not in html
    assert '<input id="pivotOnly" type="checkbox">' in html
    assert "if (pivotsOnly && p.is_pivot !== true) return false;" in html


def _extract_js_payload(html: str, name: str):
    match = re.search(rf"^const {name} = (.*);$", html, flags=re.MULTILINE)
    assert match is not None
    return json.loads(match.group(1))


def _valid_solution_with_coordinates():
    config = load_config(FIXTURES / "config_minimal.yaml")
    communes = load_communes(config)
    travel_times = load_travel_times(config)
    compatibilities = load_compatibilities(config)
    derived = build_derived_parameters(communes, travel_times, compatibilities, config)
    bundle = build_model(derived, config)
    solver_result = solve_model(bundle, config)
    solution = extract_solution(bundle, solver_result, communes, config)
    report = validate_solution(solution, bundle, config)
    return config, bundle, solution, report, communes
