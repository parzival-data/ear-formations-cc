"""Orchestration de la resolution CP-SAT."""

from __future__ import annotations

import platform
from dataclasses import dataclass, field
from importlib import metadata
from typing import Any

from ortools.sat.python import cp_model

from cc_formation_optimizer.config import OptimizerConfig
from cc_formation_optimizer.model_builder import ModelBundle


@dataclass(frozen=True)
class SolveResult:
    """Resultat minimal d'une resolution CP-SAT.

    Attributes
    ----------
    status : str
        Statut OR-Tools converti en chaine.
    objective_value : float | None
        Valeur d'objectif retournee par le solveur si une solution existe.
    solver : cp_model.CpSolver
        Instance de solveur conservee pour lire les variables.
    wall_time_seconds : float
        Temps de resolution mesure par CP-SAT.
    best_bound : float | None
        Borne inferieure prouvee par CP-SAT (minimisation).
    gap : float | None
        Ecart relatif ``(objectif - borne) / max(1, |objectif|)`` ; 0 si
        la solution est prouvee optimale.
    info : dict[str, Any]
        Statut, objectif, borne, ecart, temps, parametres et versions,
        recopies dans ``statistiques_solution.json``.
    """

    status: str
    objective_value: float | None
    solver: cp_model.CpSolver
    wall_time_seconds: float
    best_bound: float | None = None
    gap: float | None = None
    info: dict[str, Any] = field(default_factory=dict)


def solve_model(model_bundle: ModelBundle, config: OptimizerConfig) -> SolveResult:
    """Resout un modele CP-SAT avec les parametres du YAML.

    Parameters
    ----------
    model_bundle : ModelBundle
        Modele CP-SAT construit par :func:`build_model`.
    config : OptimizerConfig
        Configuration contenant les options de solveur.

    Returns
    -------
    SolveResult
        Statut, objectif eventuel, solveur et temps de resolution.
    """

    solver = cp_model.CpSolver()
    solver_config = config.solver

    if "time_limit_seconds" in solver_config:
        solver.parameters.max_time_in_seconds = float(solver_config["time_limit_seconds"])
    if "num_workers" in solver_config:
        solver.parameters.num_search_workers = int(solver_config["num_workers"])
    if "random_seed" in solver_config and solver_config["random_seed"] is not None:
        solver.parameters.random_seed = int(solver_config["random_seed"])
    if "log_search_progress" in solver_config:
        solver.parameters.log_search_progress = bool(solver_config["log_search_progress"])

    status_code = solver.Solve(model_bundle.model)
    status = solver.StatusName(status_code)
    objective_value = None
    best_bound = None
    gap = None
    if status_code in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        objective_value = solver.ObjectiveValue()
        best_bound = solver.BestObjectiveBound()
        gap = relative_gap(objective_value, best_bound)

    info = {
        "statut": status,
        "objectif": objective_value,
        "borne_inferieure": best_bound,
        "ecart_relatif": gap,
        "temps_s": round(solver.WallTime(), 3),
        "parametres": {
            key: solver_config[key]
            for key in ("time_limit_seconds", "num_workers", "random_seed")
            if key in solver_config
        },
        "versions": solver_versions(),
    }
    return SolveResult(
        status=status,
        objective_value=objective_value,
        solver=solver,
        wall_time_seconds=solver.WallTime(),
        best_bound=best_bound,
        gap=gap,
        info=info,
    )


def relative_gap(objective: float, bound: float) -> float:
    """Ecart relatif entre l'objectif trouve et la borne prouvee.

    Parameters
    ----------
    objective : float
        Valeur de la meilleure solution.
    bound : float
        Borne inferieure prouvee par le solveur.

    Returns
    -------
    float
        ``(objective - bound) / max(1, |objective|)``, jamais negatif.
    """

    return max(0.0, (objective - bound) / max(1.0, abs(objective)))


def solver_versions() -> dict[str, str]:
    """Versions de Python, d'OR-Tools et du paquet, pour tracer un calcul."""

    def version(package: str) -> str:
        try:
            return metadata.version(package)
        except metadata.PackageNotFoundError:
            return "inconnue"

    return {
        "python": platform.python_version(),
        "ortools": version("ortools"),
        "cc_formation_optimizer": version("cc-formation-optimizer"),
    }
