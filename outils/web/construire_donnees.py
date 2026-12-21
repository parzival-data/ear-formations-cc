#!/usr/bin/env python3
"""Construit les données de la page web (``web/donnees/``) depuis le dépôt.

Sources (bibliothèque standard + PyYAML) :

- ``campagnes/referentiel/communes_geo.csv`` : communes connues ;
- ``campagnes/trajets/cache_trajets.csv`` et ``campagnes/trajets/region/`` :
  temps de trajet IGN (dernière ligne par paire orientée, minutes arrondies au
  supérieur comme ``prepare-data``), écrits par département d'origine dans
  ``trajets/DD.json`` ; ``trajets/index.json`` donne les dates de calcul ;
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


def departement(code: str) -> str:
    """Département d'une commune (même règle que ``departementDuCode`` de la page)."""
    return code[:3] if code.startswith("97") else code[:2]


def trajets(codes: list[str]) -> dict:
    """Temps IGN par département d'origine, avec dates de calcul.

    Une paire calculée à plus de ``MINUTES_MAX`` est gardée à
    ``MINUTES_MAX + 1`` : la page la sait trop longue au lieu de l'estimer.
    """
    index = {c: i for i, c in enumerate(codes)}
    dernieres: dict[tuple[str, str], tuple[str, float, bool]] = {}
    dossier = RACINE / "campagnes" / "trajets"
    # Précalcul régional (ear trajets-region) puis cache principal.
    sources = [(c, True) for c in sorted((dossier / "region").glob("cache_*.csv"))]
    sources.append((dossier / "cache_trajets.csv", False))
    for chemin, regional in sources:
        texte = chemin.read_text(encoding="utf-8")
        texte = texte[: texte.rfind("\n") + 1]  # ligne interrompue d'un calcul en cours
        for l in csv.DictReader(io.StringIO(texte)):
            o, d = l["origine"], l["destination"]
            if o in index and d in index and o != d:
                # Le calcul le plus récent fait foi (recalcul forcé, ear trajets-region).
                date = l["date_calcul"]
                if (o, d) not in dernieres or date >= dernieres[(o, d)][0]:
                    dernieres[(o, d)] = (date, float(l["minutes"]), regional)
    par_dep: dict[str, dict] = {}
    for (o, d), (date, minutes, regional) in sorted(dernieres.items()):
        dep = par_dep.setdefault(
            departement(o), {"paires": [], "date_min": date, "date_max": date, "precalcul_regional": False}
        )
        dep["paires"] += [index[o], index[d], min(math.ceil(minutes), MINUTES_MAX + 1)]
        dep["date_min"] = min(dep["date_min"], date)
        dep["date_max"] = max(dep["date_max"], date)
        dep["precalcul_regional"] |= regional
    return par_dep


def resume_trajets(par_dep: dict[str, dict]) -> dict:
    """``trajets/index.json`` : ce que la page affiche avant de charger un département."""
    jour = lambda date: date[:10]  # noqa: E731
    deps = {
        d: {
            "paires": len(v["paires"]) // 3,
            "date_min": jour(v["date_min"]),
            "date_max": jour(v["date_max"]),
            "precalcul_regional": v["precalcul_regional"],
        }
        for d, v in sorted(par_dep.items())
    }
    return {
        "source": "IGN Géoplateforme (itinéraire voiture le plus rapide)",
        "minutes_max": MINUTES_MAX,
        "paires": sum(v["paires"] for v in deps.values()),
        "date_min": min((v["date_min"] for v in deps.values()), default=None),
        "date_max": max((v["date_max"] for v in deps.values()), default=None),
        "departements": deps,
    }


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

    Sert à la page pour les paires absentes du cache. Les paires gardées comme
    « trop longues » (au-delà de ``MINUTES_MAX``) n'entrent pas dans le calage.
    """
    xs, ys = [], []
    for i in range(0, len(plat), 3):
        if plat[i + 2] > MINUTES_MAX:
            continue
        xs.append(distance_km(liste[plat[i]], liste[plat[i + 1]]))
        ys.append(plat[i + 2])
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
    a = my - b * mx
    erreur = sum(abs(a + b * x - y) for x, y in zip(xs, ys)) / n
    return {"minutes_fixes": round(a, 2), "minutes_par_km": round(b, 4), "paires": n, "erreur_moyenne_min": round(erreur, 1)}


def ecrire(chemin: Path, contenu) -> None:
    chemin.write_text(json.dumps(contenu, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{chemin.relative_to(chemin.parents[1])} : {chemin.stat().st_size // 1024} Ko")


def main() -> None:
    parseur = argparse.ArgumentParser(description=__doc__)
    parseur.add_argument("--sortie", type=Path, default=RACINE / "web" / "donnees")
    args = parseur.parse_args()
    dossier_trajets = args.sortie / "trajets"
    dossier_trajets.mkdir(parents=True, exist_ok=True)
    liste = communes()
    par_dep = trajets([c["code"] for c in liste])
    tout = [x for v in par_dep.values() for x in v["paires"]]
    ecrire(args.sortie / "communes.json", liste)
    ecrire(args.sortie / "regles.json", {**regles(), "estimation": estimation(liste, tout)})
    ecrire(dossier_trajets / "index.json", resume_trajets(par_dep))
    for ancien in dossier_trajets.glob("*.json"):
        if ancien.stem != "index" and ancien.stem not in par_dep:
            ancien.unlink()
    for dep, contenu in par_dep.items():
        ecrire(dossier_trajets / f"{dep}.json", {"departement": dep, "paires": contenu["paires"]})
    ancien = args.sortie / "trajets.json"  # format d'avant le découpage par département
    if ancien.exists():
        ancien.unlink()


if __name__ == "__main__":
    main()
