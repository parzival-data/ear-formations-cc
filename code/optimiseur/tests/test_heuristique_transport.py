"""Mini-tests de la réaffectation à sessions fixées (flot de coût minimal)."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from cc_formation_optimizer.cli import main
from cc_formation_optimizer.config import load_config
from cc_formation_optimizer.domain import Commune, TravelTime
from cc_formation_optimizer.evaluation import AssignmentRow, evaluate_solution
from cc_formation_optimizer.heuristique_transport import (
    SessionFixe,
    modifier_sessions,
    reaffecter,
    resoudre_flot,
)
from cc_formation_optimizer.heuristique_transport.reaffectation import ErreurReaffectation
from cc_formation_optimizer.parameters import build_derived_parameters

CONFIG = Path("tests/fixtures/config_minimal.yaml")


def _config(L: int, Q: int):
    config = load_config(CONFIG)
    return dataclasses.replace(config, parameters=dataclasses.replace(config.parameters, L=L, Q=Q))


def _temps(communes: list[Commune], minutes: dict[tuple[str, str], int], defaut: int = 20) -> list[TravelTime]:
    ids = [c.commune_id for c in communes]
    return [
        TravelTime(o, d, 0 if o == d else minutes.get((o, d), minutes.get((d, o), defaut)))
        for o in ids
        for d in ids
    ]


COMMUNES = [
    Commune("A", "Grande PC", 6000, "PC", "Est", 2500),  # 2 CC
    Commune("B", "TPC proche de A", 2000, "TPC", "Est", 800),
    Commune("C", "TPC proche de D", 2000, "TPC", "Nord", 800),
    Commune("D", "PC", 2000, "PC", "Nord", 800),
]


def test_flot_respecte_capacite_et_pc_hors_session_tpc():
    config = _config(L=1, Q=3)
    derived = build_derived_parameters(COMMUNES, _temps(COMMUNES, {("A", "B"): 5, ("C", "D"): 5}), [], config)
    sessions = [SessionFixe("s1", "A", "PC"), SessionFixe("s2", "C", "TPC")]
    resultat = resoudre_flot(derived, config, sessions)

    charges = {"s1": 0, "s2": 0}
    for par_session in resultat.flux.values():
        for session_id, units in par_session.items():
            charges[session_id] += units
    assert charges["s1"] <= 3 and charges["s2"] <= 3
    # C-08 : aucune commune PC (A, D) dans la session TPC.
    assert "s2" not in resultat.flux.get("A", {}) and "s2" not in resultat.flux.get("D", {})
    assert not resultat.non_affectees and not resultat.deficits


def test_session_injoignable_est_retiree_et_commune_isolee_signalee():
    config = _config(L=2, Q=10)
    communes = COMMUNES + [Commune("E", "TPC isolée", 300, "TPC", "Sud", 100)]
    # E est à plus de T = 90 min de tout le monde.
    minutes = {(c.commune_id, "E"): 200 for c in COMMUNES}
    derived = build_derived_parameters(communes, _temps(communes, minutes), [], config)
    sessions = [SessionFixe("s1", "A", "PC"), SessionFixe("s2", "E", "TPC")]
    result = reaffecter(derived, config, sessions)

    assert result.affectation["E"] == "s2"  # E rejoint sa propre session (trajet 0)...
    assert result.deficits == {"s2": 1}  # ...qui reste sous L = 2.
    assert all(result.affectation[c] == "s1" for c in "ABCD")


def test_commune_a_2_cc_coupee_est_reparee():
    # Q = 2 : 2 sessions de 2 places, 4 CC à placer, tous les trajets égaux.
    # Le flot coupe A (2 CC) en 1 + 1 ; la réparation la place entière dans une
    # session et met P1 et P2 ensemble dans l'autre.
    config = _config(L=1, Q=2)
    communes = [
        Commune("P1", "Pivot 1", 2000, "PC", "Est", 800),
        Commune("P2", "Pivot 2", 2000, "PC", "Est", 800),
        Commune("A", "Grande PC", 6000, "PC", "Est", 2500),
    ]
    derived = build_derived_parameters(communes, _temps(communes, {}, defaut=10), [], config)
    sessions = [SessionFixe("s1", "P1", "PC"), SessionFixe("s2", "P2", "PC")]
    result = reaffecter(derived, config, sessions)

    assert result.communes_reparees == ["A"]
    assert result.affectation["A"] in ("s1", "s2")
    autre = "s2" if result.affectation["A"] == "s1" else "s1"
    assert result.affectation["P1"] == result.affectation["P2"] == autre


def test_objectif_egal_a_evaluate():
    config = _config(L=1, Q=3)
    times = _temps(COMMUNES, {("A", "B"): 5, ("C", "D"): 5}, defaut=40)
    derived = build_derived_parameters(COMMUNES, times, [], config)
    sessions = [SessionFixe("s1", "A", "PC"), SessionFixe("s2", "D", "PC")]
    result = reaffecter(derived, config, sessions)

    by_session = {s.id_session: s for s in result.sessions}
    rows = [
        AssignmentRow(c, s, by_session[s].pivot_id, by_session[s].type_session)
        for c, s in result.affectation.items()
    ]
    evaluation = evaluate_solution("flot", rows, COMMUNES, times, config)
    assert evaluation.is_feasible
    assert evaluation.objective["total"] == result.objectif["total"]
    # A (2 CC) et B dans s1, C et D dans s2 : trajet 5 + 5, mixité 2 CC TPC.
    assert result.objectif == {"trajet": 10, "eligibilite": 0, "mixite": 2, "total": 100 * 10 + 20 * 2}


def test_modifier_sessions_ferme_et_ouvre():
    sessions = [SessionFixe("s1", "A", "PC"), SessionFixe("s2", "C", "TPC")]
    nouvelles = modifier_sessions(sessions, ["s2"], ["D", "B:tpc"], COMMUNES)
    assert nouvelles == [
        SessionFixe("s1", "A", "PC"),
        SessionFixe("N1_D", "D", "PC"),
        SessionFixe("N2_B", "B", "TPC"),
    ]
    with pytest.raises(ErreurReaffectation):
        modifier_sessions(sessions, ["inconnue"], [], COMMUNES)


def test_cli_reassign_ecrit_une_solution_evaluable(tmp_path, capsys):
    depart = tmp_path / "depart.csv"
    depart.write_text(
        "code_commune,id_session,code_pivot,type_session,temps_trajet_minutes\n"
        "001,a,002,PC,35\n002,a,002,PC,0\n",
        encoding="utf-8",
    )
    out = tmp_path / "out"
    code = main(["reassign", "--config", str(CONFIG), "--solution", str(depart), "--output-dir", str(out)])
    assert code == 0
    solution = out / "solutions" / "communes_affectees.csv"
    assert solution.exists() and (out / "reports" / "reaffectation.md").exists()
    code = main(["evaluate", "--config", str(CONFIG), "--solution", f"flot={solution}",
                 "--output-dir", str(tmp_path / "eval")])
    assert code == 0
    assert "flot: realisable" in capsys.readouterr().out
