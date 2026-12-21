from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from cc_formation_optimizer.cli import main
from cc_formation_optimizer.config import load_config
from cc_formation_optimizer.domain import Commune, TravelTime
from cc_formation_optimizer.menu import ecrire_menu, resoudre_menu
from cc_formation_optimizer.parameters import build_derived_parameters
from cc_formation_optimizer.poids import ErreurPoids, poids_compatibles, preferences_inverses


FIXTURES = Path(__file__).parent / "fixtures"


def _instance():
    """8 communes sur une ligne, 10 min entre voisines ; deux petites PC (pivots interdits en PC)."""

    config = load_config(FIXTURES / "config_minimal.yaml")
    params = dataclasses.replace(
        config.parameters,
        T=40,
        Q=4,
        L=1,
        formation_budgets=dataclasses.replace(config.parameters.formation_budgets, B=6, f=5, k=1),
    )
    config = dataclasses.replace(config, parameters=params, solver={"num_workers": 1, "random_seed": 1})
    populations = [2000, 300, 1600, 800, 1700, 400, 1800, 2500]
    categories = ["PC", "PC", "PC", "TPC", "PC", "TPC", "PC", "PC"]
    communes = [
        Commune(f"{i:03d}", f"C{i}", pop, cat) for i, (pop, cat) in enumerate(zip(populations, categories))
    ]
    temps = [
        TravelTime(a.commune_id, b.commune_id, 10 * abs(i - j))
        for i, a in enumerate(communes)
        for j, b in enumerate(communes)
        if abs(i - j) * 10 <= 40
    ]
    derived = build_derived_parameters(communes, temps, [], config)
    return config, communes, derived


def test_menu_produit_des_solutions_validees_et_contrastees(tmp_path):
    config, communes, derived = _instance()
    resultats = resoudre_menu(derived, config, communes, temps_par_etape=20)
    par_nom = {r.profil.nom: r for r in resultats}

    assert set(par_nom) == {"reference", "sobre", "trajet", "equite"}
    for r in resultats:
        assert r.validation_ok, r.profil.nom
        assert r.etapes[-1].statut == "OPTIMAL"
        # aucun pivot de coût « infini »
        assert r.indicateurs["eligibilite"] < config.parameters.eligibility_costs.infinity

    # chaque profil est au moins aussi bon que les autres sur son critère
    sessions = {n: r.indicateurs["sessions"] for n, r in par_nom.items()}
    trajet = {n: r.indicateurs["trajet_min_x_cc"] for n, r in par_nom.items()}
    pire = {n: r.indicateurs["temps_max_min"] for n, r in par_nom.items()}
    assert sessions["sobre"] == min(sessions.values())
    assert trajet["trajet"] == min(trajet.values())
    assert pire["equite"] == min(pire.values())
    # la référence a le meilleur objectif pondéré
    objectifs = {n: r.indicateurs["objectif_pondere"] for n, r in par_nom.items()}
    assert objectifs["reference"] == min(objectifs.values())

    # deux profils aux mêmes valeurs sont signalés comme identiques, pas comme dominés
    if par_nom["equite"].indicateurs == par_nom["reference"].indicateurs:
        assert par_nom["equite"].domine_par == ["identique à reference"]

    chemins = ecrire_menu(resultats, tmp_path, 0.0)
    texte = chemins["markdown"].read_text(encoding="utf-8")
    assert "Menu de solutions contrastées" in texte
    assert "Écart prouvé" in texte


def test_poids_retrouve_des_preferences_coherentes():
    solutions = {
        "A": {"trajet_min_x_cc": 100, "eligibilite": 0, "mixite": 0, "sessions": 10, "temps_max_min": 40},
        "B": {"trajet_min_x_cc": 80, "eligibilite": 500, "mixite": 0, "sessions": 10, "temps_max_min": 40},
        "C": {"trajet_min_x_cc": 130, "eligibilite": 0, "mixite": 0, "sessions": 8, "temps_max_min": 55},
    }
    resultat = poids_compatibles(solutions, preferences_inverses("A", solutions))
    assert resultat.coherent
    assert resultat.violees == []
    # préférer A à B : 20 minutes × CC valent moins que 500 points de coût de pivot
    assert resultat.equivalents_trajet["eligibilite"] * 500 > 20
    bas, haut = resultat.intervalles["eligibilite"]
    assert bas == pytest.approx(20 / 500)


def test_poids_signale_une_solution_dominee():
    solutions = {
        "bonne": {"trajet_min_x_cc": 50, "eligibilite": 0, "mixite": 0, "sessions": 5, "temps_max_min": 30},
        "dominee": {"trajet_min_x_cc": 60, "eligibilite": 100, "mixite": 2, "sessions": 6, "temps_max_min": 35},
    }
    resultat = poids_compatibles(solutions, [("dominee", "bonne")])
    assert not resultat.coherent
    assert resultat.violees == [("dominee", "bonne")]
    with pytest.raises(ErreurPoids):
        poids_compatibles(solutions, [])


def test_cli_poids_inverse(tmp_path):
    menu_csv = tmp_path / "menu.csv"
    menu_csv.write_text(
        "profil,sessions,trajet_min_x_cc,temps_max_min,eligibilite,mixite\n"
        "reference,10,100,40,0,0\n"
        "sobre,8,130,55,0,0\n",
        encoding="utf-8",
    )
    evaluation = tmp_path / "evaluation_manuel.json"
    evaluation.write_text(
        json.dumps(
            {
                "name": "manuel-juin",
                "indicators": {"sessions": 9, "temps_max_min": 45},
                "objective": {"trajet_minutes_x_cc": 120, "eligibilite": 0, "mixite_cc_tpc_en_session_pc": 0},
            }
        ),
        encoding="utf-8",
    )
    sortie = tmp_path / "poids"
    code = main(
        [
            "poids",
            "--config",
            str(FIXTURES / "config_minimal.yaml"),
            "--menu",
            str(menu_csv),
            "--evaluation",
            str(evaluation),
            "--inverse",
            "manuel-juin",
            "--output-dir",
            str(sortie),
        ]
    )
    assert code == 0
    data = json.loads((sortie / "poids.json").read_text(encoding="utf-8"))
    assert data["coherent"] is True
    assert (sortie / "poids.md").exists()


def test_cli_menu_sur_le_mini_jeu(tmp_path):
    code = main(
        [
            "menu",
            "--config",
            str(FIXTURES / "config_minimal.yaml"),
            "--temps-par-etape",
            "10",
            "--export",
            "--output-dir",
            str(tmp_path),
        ]
    )
    assert code == 0
    assert (tmp_path / "menu.csv").exists()
    assert (tmp_path / "sobre" / "solutions" / "communes_affectees.csv").exists()
