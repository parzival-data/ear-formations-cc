#!/usr/bin/env python3
"""Construit les données de la page web (``web/donnees/``) depuis le dépôt.

Sources (bibliothèque standard + PyYAML) :

- ``campagnes/referentiel/communes_geo.csv`` : communes connues ;
- ``campagnes/trajets/cache_trajets.csv`` et ``campagnes/trajets/region/`` :
  temps de trajet IGN (dernière ligne par paire orientée, minutes arrondies au
  supérieur comme ``prepare-data``) ;
- ``code/optimiseur/config/config_ear2027.yaml`` : règles du modèle (CC par
  commune, emplacements, coûts d'éligibilité, poids).

La page choisit elle-même les sessions (liste nouvelle, D-035) : aucune
solution passée n'est publiée.

Usage : ``python3 outils/web/construire_donnees.py [--sortie DOSSIER]``.
"""

from __future__ import annotations

import argparse
import csv
import io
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
    dernieres: dict[tuple[str, str], tuple[str, float]] = {}
    dossier = RACINE / "campagnes" / "trajets"
    # Cache principal et précalcul régional (ear trajets-region).
    for chemin in [*sorted((dossier / "region").glob("cache_*.csv")), dossier / "cache_trajets.csv"]:
        texte = chemin.read_text(encoding="utf-8")
        texte = texte[: texte.rfind("\n") + 1]  # ligne interrompue d'un calcul en cours
        for l in csv.DictReader(io.StringIO(texte)):
            o, d = l["origine"], l["destination"]
            if o in index and d in index and o != d:
                # Le calcul le plus récent fait foi (recalcul forcé, ear trajets-region).
                date = l["date_calcul"]
                if (o, d) not in dernieres or date >= dernieres[(o, d)][0]:
                    dernieres[(o, d)] = (date, float(l["minutes"]))
    plat: list[int] = []
    for (o, d), (_, minutes) in sorted(dernieres.items()):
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
    }


def distance_km(a: dict, b: dict) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (a["lat"], a["lon"], b["lat"], b["lon"]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


def estimation(liste: list[dict], plat: list[int]) -> dict:
    """Droite minutes = a + b x km (moindres carrés) sur les temps IGN du cache.

    Sert à la page pour les paires qui touchent une commune absente du cache.
    """
    xs, ys = [], []
    for i in range(0, len(plat), 3):
        xs.append(distance_km(liste[plat[i]], liste[plat[i + 1]]))
        ys.append(plat[i + 2])
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
    a = my - b * mx
    erreur = sum(abs(a + b * x - y) for x, y in zip(xs, ys)) / n
    return {"minutes_fixes": round(a, 2), "minutes_par_km": round(b, 4), "paires": n, "erreur_moyenne_min": round(erreur, 1)}


def main() -> None:
    parseur = argparse.ArgumentParser(description=__doc__)
    parseur.add_argument("--sortie", type=Path, default=RACINE / "web" / "donnees")
    args = parseur.parse_args()
    args.sortie.mkdir(parents=True, exist_ok=True)
    liste = communes()
    temps = trajets([c["code"] for c in liste])
    fichiers = {
        "communes.json": liste,
        "trajets.json": temps,
        "regles.json": {**regles(), "estimation": estimation(liste, temps["paires"])},
    }
    for nom, contenu in fichiers.items():
        (args.sortie / nom).write_text(json.dumps(contenu, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(f"{nom} : {(args.sortie / nom).stat().st_size // 1024} Ko")


if __name__ == "__main__":
    main()
