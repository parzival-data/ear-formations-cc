"""Précalcul régional des trajets : paires, reprise, cache par département."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

pytest.importorskip("travel_times")

from ear_campagne.referentiel import InfoCommune, Referentiel
from ear_campagne.region import chemin_region, paires_region, precalculer
from travel_times.models import RouteResult


def commune(code, lat, lon, pop):
    return InfoCommune(code, f"C{code}", lat, lon, "mairie", pop, code[:2], "2026-12-04")


def test_paires_rayon_et_population():
    communes = [
        commune("01001", 46.0, 5.0, 2000),
        commune("01002", 46.1, 5.0, 300),   # trop petite pour accueillir
        commune("01003", 46.0, 5.1, 800),
        commune("01004", 47.0, 5.0, 900),   # à plus de 100 km
    ]
    paires = {(p.origin_insee, p.destination_insee) for p in paires_region(communes, rayon_km=30, pop_min_lieu=500)}
    assert paires == {("01001", "01003"), ("01002", "01001"), ("01002", "01003"), ("01003", "01001")}


class FauxClient:
    def __init__(self):
        self.appels = []

    def route(self, origine, destination):
        self.appels.append((origine.insee_code, destination.insee_code))
        return RouteResult(origine.insee_code, destination.insee_code, "ok", duration_sec=600,
                           distance_m=8000, resource="bdtopo-osrm")

    def close(self):
        pass


def preparer(racine: Path) -> None:
    Referentiel([commune("01001", 46.0, 5.0, 2000)]).enregistrer(racine / "campagnes/referentiel/communes_geo.csv")
    config = racine / "code/temps-trajet/config"
    config.mkdir(parents=True)
    (config / "settings.yml").write_text(
        "shared_cache:\n"
        '  path: "../../campagnes/trajets/cache_trajets.csv"\n'
        '  seed_sqlite_path: "../../absent.sqlite"\n'
        '  region_dir: "../../campagnes/trajets/region"\n'
        "ign:\n  max_workers: 1\n",
        encoding="utf-8",
    )


def geo_api(url):
    assert "/departements/01/" in url
    return [
        {"code": "01001", "nom": "Autre nom", "population": 1, "centre": {"coordinates": [9.0, 9.0]}},
        {"code": "01003", "nom": "C", "population": 800, "centre": {"coordinates": [5.1, 46.0]}},
    ]


def test_precalcul_reprise_et_cache_par_departement(tmp_path):
    preparer(tmp_path)
    messages = []
    client = FauxClient()
    bilan = precalculer(tmp_path, ("01",), rayon_km=30, telecharger=geo_api, client=client,
                        afficher=messages.append, max_paires=1)
    # Commune déjà connue intacte ; 01003 ajoutée.
    ref = Referentiel.charger(tmp_path / "campagnes/referentiel/communes_geo.csv")
    assert ref.get("01001").nom_commune == "C01001" and ref.get("01003") is not None
    assert bilan["paires"] == 2 and bilan["calculees"] == 1 and len(client.appels) == 1
    lignes = list(csv.DictReader(chemin_region(tmp_path, "01").open(encoding="utf-8")))
    assert len(lignes) == 1 and lignes[0]["minutes"] == "10.0"
    # Reprise : seule la paire restante est demandée.
    bilan = precalculer(tmp_path, ("01",), rayon_km=30, telecharger=geo_api, client=client,
                        afficher=messages.append)
    assert bilan["deja_connues"] == 1 and bilan["calculees"] == 1 and len(client.appels) == 2
    assert precalculer(tmp_path, ("01",), rayon_km=30, hors_ligne=True, afficher=messages.append)["manquantes"] == 0


def test_recalcul_force_et_plus_recent_gagne(tmp_path):
    preparer(tmp_path)
    client = FauxClient()
    precalculer(tmp_path, ("01",), rayon_km=30, telecharger=geo_api, client=client, afficher=lambda m: None)
    assert len(client.appels) == 2
    # Rien à refaire sans demande ; --recalculer 01003 refait ses deux trajets.
    bilan = precalculer(tmp_path, ("01",), rayon_km=30, hors_ligne=True, afficher=lambda m: None)
    assert bilan["manquantes"] == 0
    bilan = precalculer(tmp_path, ("01",), rayon_km=30, recalculer=("01003",), telecharger=geo_api,
                        client=client, afficher=lambda m: None)
    assert bilan["calculees"] == 2 and len(client.appels) == 4
    # --avant une date future : tout est refait.
    bilan = precalculer(tmp_path, ("01",), rayon_km=30, avant="2999-01-01", hors_ligne=True,
                        afficher=lambda m: None)
    assert bilan["manquantes"] == 2
    with pytest.raises(ValueError, match="hors des départements"):
        precalculer(tmp_path, ("01",), recalculer=("38185",), hors_ligne=True, afficher=lambda m: None)


def test_origines_filtre_et_ordonne(tmp_path):
    preparer(tmp_path)
    client = FauxClient()
    messages = []
    bilan = precalculer(tmp_path, ("01",), rayon_km=30, origines=("01",), telecharger=geo_api, client=client,
                        afficher=messages.append)
    assert bilan["calculees"] == 2 and any("Origines 01" in m for m in messages)
    preparer(tmp_path / "b")
    with pytest.raises(ValueError, match="origine hors"):
        precalculer(tmp_path / "b", ("01",), rayon_km=30, origines=("38",), telecharger=geo_api,
                    client=FauxClient(), afficher=lambda m: None)