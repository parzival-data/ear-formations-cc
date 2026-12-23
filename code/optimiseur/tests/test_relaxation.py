from __future__ import annotations

import copy
import json
from pathlib import Path

import cc_formation_optimizer.relaxation as relaxation
from cc_formation_optimizer.config import config_from_dict, load_config, relaxed_T_values
from cc_formation_optimizer.domain import Commune, TravelTime
from cc_formation_optimizer.relaxation import PC_TO_TPC_CONSTRAINT_MESSAGE, export_relaxation_reports, run_relaxation_workflow
from cc_formation_optimizer.solver import SolveResult


FIXTURES = Path(__file__).parent / "fixtures"


def test_feasible_instance_stops_at_initial_level(valid_solution_bundle) -> None:
    _config_path, config, _bundle, _solution, _report, communes = valid_solution_bundle
    travel_times = [
        TravelTime("001", "001", 0),
        TravelTime("001", "002", 10),
        TravelTime("002", "001", 10),
        TravelTime("002", "002", 0),
    ]

    result = run_relaxation_workflow(config, communes, travel_times, [])

    assert result.accepted_attempt is not None
    assert result.accepted_attempt.level == 1
    assert len(result.attempts) == 1


def test_infeasible_instance_becomes_feasible_after_T_relaxation() -> None:
    config = _low_T_config()
    original_raw = copy.deepcopy(config.raw)
    communes = _communes()
    travel_times = [
        TravelTime("001", "001", 0),
        TravelTime("002", "001", 10),
        TravelTime("002", "002", 0),
    ]

    result = run_relaxation_workflow(config, communes, travel_times, [])

    assert result.accepted_attempt is not None
    assert result.accepted_attempt.level == 4
    assert any(change.parameter == "parameters.T" for change in result.accepted_attempt.parameter_changes)
    assert config.raw == original_raw
    assert result.pc_to_tpc_constraint_note == PC_TO_TPC_CONSTRAINT_MESSAGE


def test_relaxation_reports_write_journal_final_config_and_report(tmp_path: Path) -> None:
    config = _low_T_config()
    result = run_relaxation_workflow(
        config,
        _communes(),
        [TravelTime("001", "001", 0), TravelTime("002", "001", 10), TravelTime("002", "002", 0)],
        [],
    )

    paths = export_relaxation_reports(result, FIXTURES / "config_minimal.yaml", tmp_path)

    assert paths["journal"].exists()
    assert paths["report"].exists()
    assert paths["final_config"].exists()
    journal = json.loads(paths["journal"].read_text(encoding="utf-8"))
    assert len(journal) == len(result.attempts)
    assert any(item["parameter_changes"] for item in journal)
    assert "PC -> session TPC" in paths["report"].read_text(encoding="utf-8")


def test_relaxation_journal_is_written_even_on_failure(tmp_path: Path) -> None:
    raw = copy.deepcopy(load_config(FIXTURES / "config_minimal.yaml").raw)
    raw["parameters"]["formation_budgets"] = {"B": 0, "f": 0, "k": 0}
    raw["relaxation"] = {"enabled": False}
    config = config_from_dict(raw)

    result = run_relaxation_workflow(config, _communes(), [TravelTime("001", "001", 0)], [])
    paths = export_relaxation_reports(result, FIXTURES / "config_minimal.yaml", tmp_path)

    assert result.accepted_attempt is None
    assert paths["journal"].exists()
    assert "final_config" not in paths


def _impose_statuts(monkeypatch, statuts: list[str], duree: float = 0.0):
    """Remplace le solveur : un statut par tentative ; renvoie les limites de temps recues."""

    horloge = [0.0]
    limites = []

    def solve(_bundle, config):
        limites.append(config.solver.get("time_limit_seconds"))
        horloge[0] += duree
        return SolveResult(statuts[len(limites) - 1], None, None, duree)

    monkeypatch.setattr(relaxation, "solve_model", solve)
    monkeypatch.setattr(relaxation.time, "monotonic", lambda: horloge[0])
    return limites


def _config_tous_niveaux(limite: int | None = None, budget: int | None = None):
    raw = copy.deepcopy(load_config(FIXTURES / "config_minimal.yaml").raw)
    raw["parameters"]["L"] = 2  # le niveau A-5 a ainsi une valeur plus basse a essayer
    if limite is not None:
        raw["solver"] = {"time_limit_seconds": limite}
    if budget is not None:
        raw["relaxation"]["total_time_limit_seconds"] = budget
    return config_from_dict(raw)


TRAJETS = [TravelTime("001", "001", 0), TravelTime("002", "001", 10), TravelTime("002", "002", 0)]


def test_time_out_does_not_relax_rules(monkeypatch) -> None:
    _impose_statuts(monkeypatch, ["UNKNOWN"])
    result = run_relaxation_workflow(_config_tous_niveaux(), _communes(), TRAJETS, [])
    assert result.accepted_attempt is None
    assert [a.solver_status for a in result.attempts] == ["UNKNOWN"]


def test_cost_only_levels_are_skipped_after_infeasible(monkeypatch) -> None:
    _impose_statuts(monkeypatch, ["INFEASIBLE"] * 20)
    result = run_relaxation_workflow(_config_tous_niveaux(), _communes(), TRAJETS, [])
    assert [a.level for a in result.attempts] == [1, 4, 5, 6, 7]


def test_total_time_budget_bounds_all_attempts(monkeypatch) -> None:
    limites = _impose_statuts(monkeypatch, ["INFEASIBLE"] * 20, duree=40)
    result = run_relaxation_workflow(_config_tous_niveaux(60, 100), _communes(), TRAJETS, [])
    assert limites == [60, 60, 20]
    assert [a.solver_status for a in result.attempts] == ["INFEASIBLE"] * 3 + ["NOT_RUN"]
    assert "epuise" in result.attempts[-1].error_message


def test_relaxed_T_values_round_up() -> None:
    assert relaxed_T_values(60, {"T_increase_factors": [1.1, 1.2, 1.3]}) == [66, 72, 78]
    assert relaxed_T_values(50, {"T_increase_factors": [1.1]}) == [56]  # 50 x 1,1 = 55,000000000000007
    assert relaxed_T_values(60, {}) == []


def _low_T_config():
    raw = copy.deepcopy(load_config(FIXTURES / "config_minimal.yaml").raw)
    raw["parameters"]["T"] = 5
    raw["parameters"]["formation_budgets"] = {"B": 1, "f": 1, "k": 0}
    raw["relaxation"] = {
        "enabled": True,
        "w_m_values": [],
        "tpc_eligibility_cost_factors": [],
        "T_increase_factors": [3.0],
        "L_decrease_steps": [],
        "Q_increase_steps": [],
        "budget_increase_steps": {},
        "allow_replace_large_costs": False,
    }
    return config_from_dict(raw)


def _communes() -> list[Commune]:
    return [
        Commune("001", "Commune PC", 6000, "PC", "Est", 2500, 45.76, 4.84),
        Commune("002", "Commune TPC", 400, "TPC", "Nord", 180, 45.85, 4.90),
    ]
