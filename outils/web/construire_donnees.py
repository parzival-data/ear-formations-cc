#!/usr/bin/env python3
"""Construit les données de la page web (``web/donnees/``) depuis le dépôt.

Sources (bibliothèque standard + PyYAML) :

- ``campagnes/referentiel/communes_geo.csv`` : communes connues ;
- ``campagnes/trajets/cache_trajets.csv`` : temps de trajet IGN (dernière ligne
  par paire orientée, minutes arrondies au supérieur comme ``prepare-data``) ;
- ``code/optimiseur/config/config_ear2027.yaml`` : règles du modèle (CC par
  commune, emplacements, coûts d'éligibilité, poids).

La page choisit elle-même les sessions (liste nouvelle, D-035) : aucune
solution passée n'est publiée.

Usage : ``python3 outils/web/construire_donnees.py [--sortie DOSSIER]``.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path

import yaml

RACINE = Path(__file__).resolve().parents[2]
MINUTES_MAX = 120


def communes() -> list[dict]:
    with (RACINE / "campagnes" / "referentiel" / "communes_geo.csv").open(encoding="utf-8") as f:
        return [
            {
                "code": l["code_commune"],
                "nom": l["nom_commune"],
                "lat": float(l["latitude"]),
                "lon": float(l["longitude"]),
                "pop": int(l["population"]) if l["population"] else None,
            }
            for l in csv.DictReader(f)
            if l["latitude"] and l["longitude"]
        ]


def trajets(codes: list[str]) -> dict:
    index = {c: i for i, c in enumerate(codes)}
    dernieres: dict[tuple[str, str], float] = {}
    with (RACINE / "campagnes" / "trajets" / "cache_trajets.csv").open(encoding="utf-8") as f:
        for l in csv.DictReader(f):
            o, d = l["origine"], l["destination"]
            if o in index and d in index and o != d:
                dernieres[(o, d)] = float(l["minutes"])
    plat: list[int] = []
    for (o, d), minutes in sorted(dernieres.items()):
        m = math.ceil(minutes)
        if m <= MINUTES_MAX:
            plat += [index[o], index[d], m]
    return {"minutes_max": MINUTES_MAX, "source": "IGN Géoplateforme (cache du dépôt)", "paires": plat}


def regles() -> dict:
    config = yaml.safe_load(
        (RACINE / "code" / "optimiseur" / "config" / "config_ear2027.yaml").read_text(encoding="utf-8")
    )
    p = config["parameters"]
    return {
        "cc_count": p["cc_count"],
        "pivot_slots": p["pivot_slots"],
        "objective_weights": p["objective_weights"],
        "eligibility_costs": p["eligibility_costs"],
        "defauts": {"T": p["T"], "Q": p["Q"], "L": p["L"], **{k: p["formation_budgets"][k] for k in ("f", "k")}},
        "vitesse_estimation_kmh": 55.0,
        "facteur_detour_estimation": 1.25,
    }


def main() -> None:
    parseur = argparse.ArgumentParser(description=__doc__)
    parseur.add_argument("--sortie", type=Path, default=RACINE / "web" / "donnees")
    args = parseur.parse_args()
    args.sortie.mkdir(parents=True, exist_ok=True)
    liste = communes()
    fichiers = {
        "communes.json": liste,
        "trajets.json": trajets([c["code"] for c in liste]),
        "regles.json": regles(),
    }
    for nom, contenu in fichiers.items():
        (args.sortie / nom).write_text(json.dumps(contenu, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(f"{nom} : {(args.sortie / nom).stat().st_size // 1024} Ko")


if __name__ == "__main__":
    main()
