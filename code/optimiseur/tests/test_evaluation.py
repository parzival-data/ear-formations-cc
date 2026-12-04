from pathlib import Path

from cc_formation_optimizer.cli import main
from cc_formation_optimizer.config import load_config
from cc_formation_optimizer.domain import Commune, TravelTime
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
