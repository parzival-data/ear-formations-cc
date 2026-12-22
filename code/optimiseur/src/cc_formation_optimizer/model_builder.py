"""Construction du modele OR-Tools CP-SAT."""

from __future__ import annotations

from dataclasses import dataclass

from ortools.sat.python import cp_model

from cc_formation_optimizer.config import OptimizerConfig
from cc_formation_optimizer.domain import FormationSlot
from cc_formation_optimizer.parameters import DerivedParameters


SlotKey = tuple[str, int]
AssignmentKey = tuple[str, str, int]


@dataclass(frozen=True)
class ModelBundle:
    """Modele CP-SAT et variables utiles a l'extraction de solution.

    Attributes
    ----------
    model : cp_model.CpModel
        Modele CP-SAT construit.
    x : dict[AssignmentKey, cp_model.IntVar]
        Variables d'affectation d'une commune a un slot.
    y : dict[SlotKey, cp_model.IntVar]
        Variables d'ouverture de slot.
    z : dict[SlotKey, cp_model.IntVar]
        Variables indiquant si le slot ouvert est une session TPC.
    d : dict[SlotKey, cp_model.IntVar]
        Variables de mixite residuelle pour les sessions PC.
    derived : DerivedParameters
        Parametres derives utilises pour construire le modele.
    slots : tuple[FormationSlot, ...]
        Slots potentiels disponibles.
    objective_terms : dict[str, cp_model.LinearExpr]
        Composantes non ponderees de l'objectif.
    """

    model: cp_model.CpModel
    x: dict[AssignmentKey, cp_model.IntVar]
    y: dict[SlotKey, cp_model.IntVar]
    z: dict[SlotKey, cp_model.IntVar]
    d: dict[SlotKey, cp_model.IntVar]
    derived: DerivedParameters
    slots: tuple[FormationSlot, ...]
    objective_terms: dict[str, cp_model.LinearExpr]


def build_model(derived: DerivedParameters, config: OptimizerConfig) -> ModelBundle:
    """Construit la formulation CP-SAT complete du modele.

    Parameters
    ----------
    derived : DerivedParameters
        Ensembles, trajets admissibles, compatibilites et couts de pivots.
    config : OptimizerConfig
        Configuration contenant les capacites, budgets et poids d'objectif.

    Returns
    -------
    ModelBundle
        Modele CP-SAT et dictionnaires de variables necessaires a l'extraction
        de la solution.
    """

    model = cp_model.CpModel()
    slot_keys = tuple((slot.pivot_id, slot.slot_index) for slot in derived.S)

    y = {slot_key: model.NewBoolVar(f"y[{slot_key[0]},{slot_key[1]}]") for slot_key in slot_keys}
    z = {slot_key: model.NewBoolVar(f"z[{slot_key[0]},{slot_key[1]}]") for slot_key in slot_keys}
    d = {slot_key: model.NewIntVar(0, config.parameters.Q, f"d[{slot_key[0]},{slot_key[1]}]") for slot_key in slot_keys}
    x = _create_assignment_variables(model, derived)
    x_by_commune, x_by_slot = _index_assignments(x)

    _add_unique_assignment_constraints(model, derived, x_by_commune)
    _add_opening_constraints(model, x, y)
    _add_capacity_constraints(model, derived, config, x_by_slot, y, slot_keys)
    _add_z_y_consistency_constraints(model, y, z)
    _add_budget_constraints(model, config, y, z, slot_keys)
    _add_pc_pivot_order_constraints(model, derived, y)
    _add_pc_to_tpc_asymmetry_constraints(model, derived, x, z)
    _add_mixing_constraints(model, derived, config, x_by_slot, z, d, slot_keys)

    _add_imposed_place_constraints(model, derived, config, y, z)

    objective_terms = _build_objective_terms(derived, config, x, y, z, d, slot_keys)
    model.Minimize(
        config.parameters.objective_weights.w_t * objective_terms["travel"]
        + config.parameters.objective_weights.w_e * objective_terms["eligibility"]
        + config.parameters.objective_weights.w_m * objective_terms["mixing"]
    )

    return ModelBundle(
        model=model,
        x=x,
        y=y,
        z=z,
        d=d,
        derived=derived,
        slots=derived.S,
        objective_terms=objective_terms,
    )


def _create_assignment_variables(
    model: cp_model.CpModel,
    derived: DerivedParameters,
) -> dict[AssignmentKey, cp_model.IntVar]:
    x: dict[AssignmentKey, cp_model.IntVar] = {}
    for commune_id in derived.C:
        for slot in derived.S:
            pivot_id = slot.pivot_id
            if derived.a_ij[(commune_id, pivot_id)] == 1 and derived.b_ij[(commune_id, pivot_id)] == 1:
                key = (commune_id, pivot_id, slot.slot_index)
                x[key] = model.NewBoolVar(f"x[{commune_id},{pivot_id},{slot.slot_index}]")
    return x


def _index_assignments(
    x: dict[AssignmentKey, cp_model.IntVar],
) -> tuple[dict[str, list[tuple[AssignmentKey, cp_model.IntVar]]], dict[SlotKey, list[tuple[AssignmentKey, cp_model.IntVar]]]]:
    """Regroupe les variables ``x`` par commune et par slot, dans l'ordre de ``x``.

    Les contraintes C-01, C-03 et C-09 parcouraient toutes les variables ``x``
    pour chaque commune ou chaque slot (cout quadratique : 150 s de
    construction sur les donnees reelles). Avec cet index, chaque contrainte
    ne lit que ses propres termes ; l'ordre des termes est inchange, donc le
    modele produit est identique.
    """

    by_commune: dict[str, list[tuple[AssignmentKey, cp_model.IntVar]]] = {}
    by_slot: dict[SlotKey, list[tuple[AssignmentKey, cp_model.IntVar]]] = {}
    for key, variable in x.items():
        commune_id, pivot_id, slot_index = key
        by_commune.setdefault(commune_id, []).append((key, variable))
        by_slot.setdefault((pivot_id, slot_index), []).append((key, variable))
    return by_commune, by_slot


def _add_unique_assignment_constraints(
    model: cp_model.CpModel,
    derived: DerivedParameters,
    x_by_commune: dict[str, list[tuple[AssignmentKey, cp_model.IntVar]]],
) -> None:
    # (1) Chaque commune est affectee exactement une fois.
    for commune_id in derived.C:
        model.Add(sum(var for _, var in x_by_commune.get(commune_id, ())) == 1)


def _add_opening_constraints(
    model: cp_model.CpModel,
    x: dict[AssignmentKey, cp_model.IntVar],
    y: dict[SlotKey, cp_model.IntVar],
) -> None:
    # (2) Pas d'affectation sans ouverture.
    for (_, pivot_id, slot_index), variable in x.items():
        model.Add(variable <= y[(pivot_id, slot_index)])


def _add_capacity_constraints(
    model: cp_model.CpModel,
    derived: DerivedParameters,
    config: OptimizerConfig,
    x_by_slot: dict[SlotKey, list[tuple[AssignmentKey, cp_model.IntVar]]],
    y: dict[SlotKey, cp_model.IntVar],
    slot_keys: tuple[SlotKey, ...],
) -> None:
    # (4) Capacite maximale et remplissage minimal.
    for pivot_id, slot_index in slot_keys:
        load = sum(
            derived.q_i[commune_id] * variable
            for (commune_id, _, _), variable in x_by_slot.get((pivot_id, slot_index), ())
        )
        model.Add(load >= config.parameters.L * y[(pivot_id, slot_index)])
        model.Add(load <= config.parameters.Q * y[(pivot_id, slot_index)])


def _add_z_y_consistency_constraints(
    model: cp_model.CpModel,
    y: dict[SlotKey, cp_model.IntVar],
    z: dict[SlotKey, cp_model.IntVar],
) -> None:
    # (5) z_jm n'a de sens que si la formation est ouverte.
    for slot_key in y:
        model.Add(z[slot_key] <= y[slot_key])


def _add_budget_constraints(
    model: cp_model.CpModel,
    config: OptimizerConfig,
    y: dict[SlotKey, cp_model.IntVar],
    z: dict[SlotKey, cp_model.IntVar],
    slot_keys: tuple[SlotKey, ...],
) -> None:
    # (6) Budgets linearises : PC = y_jm - z_jm, TPC = z_jm.
    budgets = config.parameters.formation_budgets
    model.Add(sum(y[slot_key] - z[slot_key] for slot_key in slot_keys) <= budgets.f)
    model.Add(sum(z[slot_key] for slot_key in slot_keys) <= budgets.k)


def _add_pc_pivot_order_constraints(
    model: cp_model.CpModel,
    derived: DerivedParameters,
    y: dict[SlotKey, cp_model.IntVar],
) -> None:
    # (7) Ordre d'ouverture uniquement pour les pivots PC.
    for pivot_id in derived.P:
        for slot_index in range(1, derived.M_j[pivot_id]):
            model.Add(y[(pivot_id, slot_index + 1)] <= y[(pivot_id, slot_index)])


def _add_pc_to_tpc_asymmetry_constraints(
    model: cp_model.CpModel,
    derived: DerivedParameters,
    x: dict[AssignmentKey, cp_model.IntVar],
    z: dict[SlotKey, cp_model.IntVar],
) -> None:
    # (8) Une commune PC ne peut jamais etre affectee a une formation TPC.
    pc_communes = set(derived.P)
    for (commune_id, pivot_id, slot_index), variable in x.items():
        if commune_id in pc_communes:
            model.Add(variable <= 1 - z[(pivot_id, slot_index)])


def _add_mixing_constraints(
    model: cp_model.CpModel,
    derived: DerivedParameters,
    config: OptimizerConfig,
    x_by_slot: dict[SlotKey, list[tuple[AssignmentKey, cp_model.IntVar]]],
    z: dict[SlotKey, cp_model.IntVar],
    d: dict[SlotKey, cp_model.IntVar],
    slot_keys: tuple[SlotKey, ...],
) -> None:
    # (9) Mixite residuelle : TPC placees dans une formation de type PC.
    tpc_communes = set(derived.T)
    for pivot_id, slot_index in slot_keys:
        tpc_load = sum(
            derived.q_i[commune_id] * variable
            for (commune_id, _, _), variable in x_by_slot.get((pivot_id, slot_index), ())
            if commune_id in tpc_communes
        )
        model.Add(d[(pivot_id, slot_index)] >= tpc_load - config.parameters.Q * z[(pivot_id, slot_index)])


def _add_imposed_place_constraints(
    model: cp_model.CpModel,
    derived: DerivedParameters,
    config: OptimizerConfig,
    y: dict[SlotKey, cp_model.IntVar],
    z: dict[SlotKey, cp_model.IntVar],
) -> None:
    # (10) Au moins une session dans chaque lieu impose. Sans lieu impose, le modele est inchange.
    infinity = config.parameters.eligibility_costs.infinity
    for place in config.parameters.imposed_places:
        pivot_id = place.commune_id
        if pivot_id not in derived.M_j:
            raise ValueError(f"Lieu impose absent des communes: {pivot_id}.")
        keys = [(pivot_id, index) for index in range(1, derived.M_j[pivot_id] + 1)]
        too_small_for_pc = derived.e_j_PC[pivot_id] >= infinity
        if place.session_type == "PC" and too_small_for_pc:
            raise ValueError(f"Lieu impose trop peu peuple pour une session PC: {pivot_id}.")
        if place.session_type == "TPC" or too_small_for_pc:
            model.Add(sum(z[key] for key in keys) >= 1)
        elif place.session_type == "PC":
            model.Add(sum(y[key] - z[key] for key in keys) >= 1)
        else:
            model.Add(sum(y[key] for key in keys) >= 1)


def _build_objective_terms(
    derived: DerivedParameters,
    config: OptimizerConfig,
    x: dict[AssignmentKey, cp_model.IntVar],
    y: dict[SlotKey, cp_model.IntVar],
    z: dict[SlotKey, cp_model.IntVar],
    d: dict[SlotKey, cp_model.IntVar],
    slot_keys: tuple[SlotKey, ...],
) -> dict[str, cp_model.LinearExpr]:
    travel = sum(
        derived.q_i[commune_id] * derived.tau_ij[(commune_id, pivot_id)] * variable
        for (commune_id, pivot_id, _), variable in x.items()
    )
    eligibility = sum(
        derived.e_j_PC[pivot_id] * y[(pivot_id, slot_index)]
        + (derived.e_j_TPC[pivot_id] - derived.e_j_PC[pivot_id]) * z[(pivot_id, slot_index)]
        for pivot_id, slot_index in slot_keys
    )
    mixing = sum(d[slot_key] for slot_key in slot_keys)
    return {"travel": travel, "eligibility": eligibility, "mixing": mixing}
