"""Contrainte C-10 : au moins une session dans chaque lieu imposé."""

import copy
from pathlib import Path

import pytest
import yaml

from cc_formation_optimizer.config import ConfigError, config_from_dict
from cc_formation_optimizer.domain import Commune, TravelTime
from cc_formation_optimizer.model_builder import build_model
from cc_formation_optimizer.parameters import build_derived_parameters
from cc_formation_optimizer.solution_extractor import extract_solution
from cc_formation_optimizer.solver import solve_model
from cc_formation_optimizer.validation import SolutionValidationError, validate_solution

REFERENCE = yaml.safe_load(Path("config/config_ear2027.yaml").read_text(encoding="utf-8"))
COMMUNES = [
    Commune("001", "Ville", 6000, "PC"), Commune("002", "Bourg", 2000, "PC"),
    Commune("003", "Hameau", 200, "TPC"), Commune("004", "Village", 300, "TPC"),
]
TRAJETS = [TravelTime(o.commune_id, d.commune_id, 0 if o is d else 20) for o in COMMUNES for d in COMMUNES]


def _config(lieux=None):
    brut = copy.deepcopy(REFERENCE)
    brut["parameters"].update(L=1, Q=5, formation_budgets={"B": 3, "f": 2, "k": 1})
    brut["solver"] = {"time_limit_seconds": 10, "num_workers": 1}
    if lieux is not None:
        brut["parameters"]["lieux_imposes"] = lieux
    return config_from_dict(brut)


def _resoudre(config):
    derived = build_derived_parameters(COMMUNES, TRAJETS, [], config)
    bundle = build_model(derived, config)
    resultat = solve_model(bundle, config)
    return bundle, extract_solution(bundle, resultat, COMMUNES, config)


@pytest.mark.parametrize("lieu, attendu", [
    ({"code": "003", "type": None}, {("003", "TPC")}),  # moins de 500 habitants : TPC seulement
    ({"code": "002", "type": "TPC"}, {("002", "TPC")}),
    ({"code": "002", "type": "PC"}, {("002", "PC")}),
    ({"code": "004"}, {("004", "TPC")}),
])
def test_lieu_impose_ouvert(lieu, attendu):
    config = _config([lieu])
    bundle, solution = _resoudre(config)
    assert attendu <= {(s.code_pivot, s.type_session) for s in solution.sessions}
    assert validate_solution(solution, bundle, config).is_valid


def test_validation_refuse_un_lieu_impose_sans_session():
    bundle, solution = _resoudre(_config([{"code": "003"}]))
    with pytest.raises(SolutionValidationError, match="Lieu impose sans session: 004"):
        validate_solution(solution, bundle, _config([{"code": "004"}]))


def test_modele_inchange_sans_lieu_impose():
    proto = [build_model(build_derived_parameters(COMMUNES, TRAJETS, [], c), c).model.Proto()
             for c in (_config(), _config([]))]
    assert str(proto[0]) == str(proto[1])


@pytest.mark.parametrize("lieu, message", [
    ({"code": "003", "type": "PC"}, "trop peu peuple"), ({"code": "999"}, "absent des communes")])
def test_lieu_impose_impossible(lieu, message):
    config = _config([lieu])
    with pytest.raises(ValueError, match=message):
        build_model(build_derived_parameters(COMMUNES, TRAJETS, [], config), config)


@pytest.mark.parametrize("lieux", ["003", [3], [{"code": 3}], [{"code": "003", "type": "X"}]])
def test_configuration_refusee(lieux):
    with pytest.raises(ConfigError):
        _config(lieux)
