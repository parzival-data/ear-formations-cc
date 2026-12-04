"""Referentiel des communes : nom, coordonnees, population (geo.api.gouv.fr).

Un petit CSV versionne (``campagnes/referentiel/communes_geo.csv``) garde les
communes deja connues, pour travailler sans reseau et garder des coordonnees
stables d'une annee a l'autre. Les coordonnees suivent la regle du stage
(``code/temps-trajet/src/travel_times/geocode.py``) : mairie d'abord, sinon
centre de la commune. Ce sont les points qui ont servi a calculer le cache des
temps de trajet.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, fields
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import urlopen

from ear_campagne.communes import Anomalie, CommuneLue

URL_GEO_API = "https://geo.api.gouv.fr"
CHAMPS_GEO_API = "nom,code,centre,mairie,population,codeDepartement"


@dataclass(frozen=True)
class InfoCommune:
    """Commune connue du referentiel."""

    code_commune: str
    nom_commune: str
    latitude: float | None
    longitude: float | None
    source_coordonnees: str
    population: int | None
    departement: str
    date_maj: str


@dataclass(frozen=True)
class CommuneEnrichie:
    """Commune du fichier, completee par le referentiel."""

    code_commune: str
    nom_commune: str
    categorie: str
    territoire_EAR: str
    population: int | None
    source_population: str
    logements: int | None
    latitude: float | None
    longitude: float | None
    source_coordonnees: str
    ligne: int


COLONNES_REFERENTIEL = [f.name for f in fields(InfoCommune)]
COLONNES_ENRICHIES = [f.name for f in fields(CommuneEnrichie) if f.name != "ligne"]


def departement_du_code(code: str) -> str:
    """Departement d'un code commune (2A/2B en Corse, 3 chiffres outre-mer)."""

    return code[:3] if code.startswith("97") else code[:2]


class Referentiel:
    """Communes connues, indexees par code."""

    def __init__(self, communes: Iterable[InfoCommune] = ()) -> None:
        self.communes: dict[str, InfoCommune] = {c.code_commune: c for c in communes}

    def __contains__(self, code: str) -> bool:
        return code in self.communes

    def __len__(self) -> int:
        return len(self.communes)

    def get(self, code: str) -> InfoCommune | None:
        return self.communes.get(code)

    def ajouter(self, communes: Iterable[InfoCommune]) -> int:
        """Ajoute ou remplace des communes ; renvoie le nombre traite."""

        n = 0
        for commune in communes:
            self.communes[commune.code_commune] = commune
            n += 1
        return n

    @classmethod
    def charger(cls, chemin: Path) -> Referentiel:
        if not chemin.exists():
            return cls()
        with chemin.open(encoding="utf-8", newline="") as fichier:
            return cls(_info_depuis_ligne(ligne) for ligne in csv.DictReader(fichier))

    def enregistrer(self, chemin: Path) -> None:
        chemin.parent.mkdir(parents=True, exist_ok=True)
        temporaire = chemin.with_suffix(chemin.suffix + ".tmp")
        with temporaire.open("w", encoding="utf-8", newline="") as fichier:
            writer = csv.DictWriter(fichier, fieldnames=COLONNES_REFERENTIEL, lineterminator="\n")
            writer.writeheader()
            for code in sorted(self.communes):
                ligne = asdict(self.communes[code])
                writer.writerow({k: "" if v is None else v for k, v in ligne.items()})
        temporaire.replace(chemin)


def _flottant(valeur: str) -> float | None:
    return float(valeur) if valeur not in ("", None) else None


def _entier(valeur: str) -> int | None:
    return int(float(valeur)) if valeur not in ("", None) else None


def _info_depuis_ligne(ligne: dict[str, str]) -> InfoCommune:
    return InfoCommune(
        code_commune=ligne["code_commune"],
        nom_commune=ligne["nom_commune"],
        latitude=_flottant(ligne["latitude"]),
        longitude=_flottant(ligne["longitude"]),
        source_coordonnees=ligne["source_coordonnees"],
        population=_entier(ligne["population"]),
        departement=ligne["departement"],
        date_maj=ligne["date_maj"],
    )


def _lon_lat(valeur: Any) -> tuple[float, float] | None:
    if isinstance(valeur, dict) and isinstance(valeur.get("coordinates"), list):
        coordonnees = valeur["coordinates"]
        if len(coordonnees) >= 2:
            return float(coordonnees[0]), float(coordonnees[1])
    return None


def info_depuis_geo_api(element: dict[str, Any], jour: str) -> InfoCommune:
    """Convertit un element de reponse de geo.api.gouv.fr (mairie, sinon centre)."""

    point, source = _lon_lat(element.get("mairie")), "mairie"
    if point is None:
        point, source = _lon_lat(element.get("centre")), "centre"
    if point is None:
        source = "absentes"
    population = element.get("population")
    code = str(element["code"])
    return InfoCommune(
        code_commune=code,
        nom_commune=str(element.get("nom") or ""),
        latitude=point[1] if point else None,
        longitude=point[0] if point else None,
        source_coordonnees=source,
        population=int(population) if population not in (None, "") else None,
        departement=str(element.get("codeDepartement") or departement_du_code(code)),
        date_maj=jour,
    )


Telecharger = Callable[[str], Any]


def telecharger_json(url: str) -> Any:
    """Telecharge du JSON (bibliotheque standard, delai de 30 s)."""

    with urlopen(url, timeout=30) as reponse:  # noqa: S310 - URL fixe geo.api.gouv.fr
        return json.load(reponse)


def completer_depuis_geo_api(
    referentiel: Referentiel,
    codes: Iterable[str],
    *,
    telecharger: Telecharger = telecharger_json,
    tout_rafraichir: bool = False,
    jour: str | None = None,
) -> list[Anomalie]:
    """Complete le referentiel par departement (un appel par departement).

    Seuls les departements contenant un code inconnu sont appeles, sauf si
    ``tout_rafraichir`` est vrai. Renvoie les anomalies de reseau.
    """

    codes = list(codes)
    cibles = codes if tout_rafraichir else [c for c in codes if c not in referentiel]
    departements = sorted({departement_du_code(c) for c in cibles})
    return completer_departements(referentiel, departements, telecharger=telecharger, jour=jour)


def completer_departements(
    referentiel: Referentiel,
    departements: Iterable[str],
    *,
    telecharger: Telecharger = telecharger_json,
    jour: str | None = None,
) -> list[Anomalie]:
    """Ajoute au referentiel toutes les communes des departements donnes."""

    jour = jour or date.today().isoformat()
    anomalies: list[Anomalie] = []
    for departement in departements:
        url = f"{URL_GEO_API}/departements/{departement}/communes?" + urlencode(
            {"fields": CHAMPS_GEO_API, "format": "json"}
        )
        try:
            reponse = telecharger(url)
        except Exception as exc:  # reseau, HTTP, JSON : tout devient un message lisible
            anomalies.append(
                Anomalie(f"geo.api.gouv.fr injoignable pour le département {departement} : {exc}")
            )
            continue
        if not isinstance(reponse, list):
            anomalies.append(Anomalie(f"réponse inattendue de geo.api.gouv.fr ({departement})"))
            continue
        referentiel.ajouter(info_depuis_geo_api(e, jour) for e in reponse if isinstance(e, dict))
    return anomalies


def enrichir(
    communes: list[CommuneLue], referentiel: Referentiel
) -> tuple[list[CommuneEnrichie], list[Anomalie]]:
    """Ajoute nom, coordonnees et population aux communes du fichier.

    Un code absent du referentiel (apres appel a geo.api.gouv.fr) est une
    erreur bloquante : commune fusionnee, nouvelle ou code errone.
    """

    enrichies: list[CommuneEnrichie] = []
    anomalies: list[Anomalie] = []
    for commune in communes:
        info = referentiel.get(commune.code_commune)
        if info is None:
            anomalies.append(
                Anomalie(
                    f"code {commune.code_commune} inconnu : commune fusionnée ou code erroné ?",
                    commune.ligne,
                )
            )
            continue
        if info.latitude is None or info.longitude is None:
            anomalies.append(
                Anomalie(f"pas de coordonnées pour la commune {commune.code_commune}", commune.ligne)
            )
            continue
        if commune.population is not None:
            population, source = commune.population, "fichier"
        elif info.population is not None:
            population, source = info.population, "geo.api.gouv.fr"
        else:
            anomalies.append(
                Anomalie(
                    f"population inconnue pour {commune.code_commune} : à renseigner dans le fichier",
                    commune.ligne,
                )
            )
            continue
        if commune.nom_commune and commune.nom_commune != info.nom_commune:
            anomalies.append(
                Anomalie(
                    f"nom « {commune.nom_commune} » différent du nom officiel « {info.nom_commune} »"
                    f" pour le code {commune.code_commune} : vérifier le code",
                    commune.ligne,
                    bloquante=False,
                )
            )
        enrichies.append(
            CommuneEnrichie(
                code_commune=commune.code_commune,
                nom_commune=info.nom_commune,
                categorie=commune.categorie,
                territoire_EAR=commune.territoire_EAR,
                population=population,
                source_population=source,
                logements=commune.logements,
                latitude=info.latitude,
                longitude=info.longitude,
                source_coordonnees=info.source_coordonnees,
                ligne=commune.ligne,
            )
        )
    return enrichies, anomalies


def ecrire_communes_enrichies(chemin: Path, communes: list[CommuneEnrichie]) -> None:
    """Ecrit ``communes_enrichies.csv`` (une ligne par commune)."""

    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("w", encoding="utf-8", newline="") as fichier:
        writer = csv.DictWriter(fichier, fieldnames=COLONNES_ENRICHIES, lineterminator="\n")
        writer.writeheader()
        for commune in communes:
            ligne = asdict(commune)
            ligne.pop("ligne")
            writer.writerow({k: "" if v is None else v for k, v in ligne.items()})


def importer_communes_geocodees(lignes: Iterable[dict[str, str]], jour: str) -> list[InfoCommune]:
    """Convertit les lignes de ``cities_geocoded.ods`` (stage, juin 2026)."""

    infos = []
    for ligne in lignes:
        if (ligne.get("geocode_status") or "") != "ok":
            continue
        code = str(ligne["insee_code"]).strip()
        infos.append(
            InfoCommune(
                code_commune=code,
                nom_commune=str(ligne.get("name") or ""),
                latitude=_flottant(str(ligne.get("lat") or "")),
                longitude=_flottant(str(ligne.get("lon") or "")),
                source_coordonnees=str(ligne.get("coord_source") or ""),
                population=_entier(str(ligne.get("population") or "")),
                departement=str(ligne.get("department_code") or departement_du_code(code)),
                date_maj=jour,
            )
        )
    return infos
