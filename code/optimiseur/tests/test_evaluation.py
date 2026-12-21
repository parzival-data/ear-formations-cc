from pathlib import Path

from cc_formation_optimizer.cli import main
from cc_formation_optimizer.config import load_config
from cc_formation_optimizer.domain import Commune, Compatibility, TravelTime
from cc_formation_optimizer.evaluation import AssignmentRow, evaluate_solution, read_assignments

CONFIG = Path("tests/fixtures/config_minimal.yaml")
COMMUNES = [
    Commune("001", "Commune PC", 6000, "PC", "Est", 2500),
    Commune("002", "Commune TPC", 400, "TPC", "Nord", 180),
]
TIMES = [
    TravelTime("001", "001", 0),
    TravelTime("001", "002", 30),
    TravelTime("002", "001", 35),
    TravelTime("002", "002", 0),
]


def test_feasible_solution_has_no_violation_and_model_objective():
    config = load_config(CONFIG)
    rows = [AssignmentRow("001", "s1", "001"), AssignmentRow("002", "s1", "001")]
    result = evaluate_solution("test", rows, COMMUNES, TIMES, config)
    assert result.is_feasible
    assert result.indicators["sessions_pc"] == 1
    # 2 CC à 0 min + 1 CC à 35 min ; pivot > 1500 hab. : éligibilité 0 ;
    # la commune TPC en session PC compte 1 CC de mixité.
    assert result.objective["trajet_minutes_x_cc"] == 35
    assert result.objective["mixite_cc_tpc_en_session_pc"] == 1
    assert result.objective["total"] == 100 * 35 + 20 * 1


def test_violations_are_counted_per_constraint():
    config = load_config(CONFIG)
    rows = [AssignmentRow("001", "s1", "002")]  # PC dans une session TPC, 002 non affectée
    result = evaluate_solution("test", rows, COMMUNES, TIMES, config)
    assert not result.is_feasible
    assert result.violations["C-08 commune PC en session TPC"] == 1
    assert result.violations["C-01 commune non affectée"] == 1


def test_reads_heuristic_and_cp_sat_formats(tmp_path):
    heuristic = tmp_path / "h.csv"
    heuristic.write_text(
        "insee_code,formation_id,medoid_insee,duration_to_medoid_min,assignment_status\n"
        "001,1,001,0,assigned_pc\n002,,,,unassigned\n",
        encoding="utf-8",
    )
    cp_sat = tmp_path / "c.csv"
    cp_sat.write_text(
        "code_commune,id_session,code_pivot,type_session,temps_trajet_minutes\n"
        "001,001_1,001,PC,0\n002,001_1,001,PC,35\n",
        encoding="utf-8",
    )
    h = read_assignments(heuristic)
    assert h[1].session_id is None
    c = read_assignments(cp_sat)
    assert c[1].session_type == "PC" and c[1].pivot_id == "001"


def test_cli_evaluate_writes_comparison(tmp_path, capsys):
    solution = tmp_path / "s.csv"
    solution.write_text(
        "code_commune,id_session,code_pivot,type_session,temps_trajet_minutes\n"
        "001,a,001,PC,0\n002,a,001,PC,35\n",
        encoding="utf-8",
    )
    code = main(
        ["evaluate", "--config", str(CONFIG), "--solution", f"essai={solution}",
         "--output-dir", str(tmp_path / "out")]
    )
    assert code == 0
    assert (tmp_path / "out" / "comparaison.md").exists()
    assert "essai: realisable" in capsys.readouterr().out


def test_cli_evaluate_min_cc_overrides_l(tmp_path, capsys):
    solution = tmp_path / "s.csv"
    solution.write_text(
        "code_commune,id_session,code_pivot,type_session,temps_trajet_minutes\n"
        "001,a,001,PC,0\n002,a,001,PC,35\n",
        encoding="utf-8",
    )
    # 3 CC dans la session : non réalisable avec L = 4, réalisable avec L = 3.
    args = ["evaluate", "--config", str(CONFIG), "--solution", f"essai={solution}"]
    assert main(args + ["--output-dir", str(tmp_path / "a"), "--min-cc", "4"]) == 0
    assert "essai: NON realisable" in capsys.readouterr().out
    assert main(args + ["--output-dir", str(tmp_path / "b"), "--min-cc", "3"]) == 0
    assert "essai: realisable" in capsys.readouterr().out
    assert "L = 3" in (tmp_path / "b" / "comparaison.md").read_text(encoding="utf-8")


# --- Alignement sur le modèle CP-SAT ---------------------------------------

COMMUNES_3 = COMMUNES + [Commune("003", "Autre PC", 3000, "PC", "Est", 1200)]
TIMES_3 = TIMES + [
    TravelTime("003", "003", 0),
    TravelTime("003", "001", 20),
    TravelTime("001", "003", 20),
]


def test_off_matrix_trip_is_a_violation_even_with_file_minutes():
    config = load_config(CONFIG)
    # 003 -> 002 absent de la matrice : interdit par le modèle (a_ij = 0),
    # même si le fichier donne un temps.
    rows = [
        AssignmentRow("001", "s1", "001"),
        AssignmentRow("002", "s1", "001"),
        AssignmentRow("003", "s2", "002", file_minutes=15),
    ]
    times = [t for t in TIMES_3 if (t.origin_id, t.destination_id) != ("003", "002")]
    result = evaluate_solution("test", rows, COMMUNES_3, times, config)
    assert not result.is_feasible
    assert result.violations["D-008 trajet absent de la matrice"] == 1
    assert result.details["temps_hors_matrice"] == ["003"]
    # Le temps du fichier sert aux indicateurs, pas à l'objectif.
    assert result.indicators["temps_max_min"] == 35
    assert result.objective["trajet_minutes_x_cc"] == 35


def test_trip_over_t_is_labelled_d008():
    config = load_config(CONFIG)  # T = 90
    times = [t if (t.origin_id, t.destination_id) != ("002", "001") else TravelTime("002", "001", 95) for t in TIMES]
    rows = [AssignmentRow("001", "s1", "001"), AssignmentRow("002", "s1", "001")]
    result = evaluate_solution("test", rows, COMMUNES, times, config)
    assert result.violations["D-008 trajet au-delà de T"] == 1


def test_constraint_labels_match_the_model_note():
    config = load_config(CONFIG)
    rows = [AssignmentRow("001", "s1", "001"), AssignmentRow("002", "s1", "001")]
    labels = set(evaluate_solution("test", rows, COMMUNES, TIMES, config).violations)
    assert "C-03 remplissage sous L" in labels
    assert "C-05 budget PC f dépassé" in labels
    assert "C-06 budget TPC k dépassé" in labels
    assert not any(label.startswith("C-04") for label in labels)


def test_more_sessions_than_pivot_slots_is_a_violation():
    config = load_config(CONFIG)  # M_TPC = 1
    rows = [
        AssignmentRow("001", "a", "001"),
        AssignmentRow("002", "b", "002", session_type="TPC"),
        AssignmentRow("003", "c", "002", session_type="PC"),
    ]
    times = TIMES_3 + [TravelTime("003", "002", 25)]
    result = evaluate_solution("test", rows, COMMUNES_3, times, config)
    assert result.violations["M_j slots du pivot dépassés"] == 1
    assert result.details["pivots_au_dela_de_M_j"] == ["002"]


def test_forbidden_compatibility_is_a_violation():
    config = load_config(CONFIG)
    rows = [AssignmentRow("001", "s1", "001"), AssignmentRow("002", "s1", "001")]
    forbidden = [Compatibility("002", "001", 0)]
    result = evaluate_solution("test", rows, COMMUNES, TIMES, config, compatibilities=forbidden)
    assert result.violations["b_ij compatibilité interdite"] == 1
    allowed = [Compatibility("002", "001", 1)]
    assert evaluate_solution("test", rows, COMMUNES, TIMES, config, compatibilities=allowed).is_feasible


def test_session_with_two_pivots_or_two_types_is_flagged():
    config = load_config(CONFIG)
    rows = [
        AssignmentRow("001", "s1", "001", session_type="PC"),
        AssignmentRow("002", "s1", "002", session_type="TPC"),
    ]
    result = evaluate_solution("test", rows, COMMUNES, TIMES, config)
    assert result.violations["session à plusieurs pivots"] == 1
    assert result.violations["type de session incohérent"] == 1
