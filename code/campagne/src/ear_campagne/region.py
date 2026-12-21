"""Précalcul des temps de trajet d'une région entière (``ear trajets-region``).

Pour chaque commune des départements choisis : trajets IGN vers toutes les
communes d'au moins ``pop_min_lieu`` habitants (lieux de formation possibles)
situées à ``rayon_km`` au plus à vol d'oiseau. Les résultats vont dans
``campagnes/trajets/region/cache_DD.csv`` (un fichier par département
d'origine, même format que le cache principal), lus ensuite par
``ear campagne`` et par la page web. Reprise automatique : une paire déjà
connue (cache principal ou régional) n'est jamais redemandée.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from ear_campagne.referentiel import (
    InfoCommune,
    Referentiel,
    Telecharger,
    completer_departements,
    departement_du_code,
    telecharger_json,
)

# Auvergne-Rhône-Alpes.
DEPARTEMENTS_ARA = ("01", "03", "07", "15", "26", "38", "42", "43", "63", "69", "73", "74")


@dataclass(frozen=True)
class Paire:
    origin_insee: str
    destination_insee: str
    air_distance_km: float


def distance_km(a: InfoCommune, b: InfoCommune) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (a.latitude, a.longitude, b.latitude, b.longitude))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


def paires_region(
    communes: list[InfoCommune], *, rayon_km: float, pop_min_lieu: int
) -> list[Paire]:
    """Paires orientées commune -> lieu possible, à ``rayon_km`` au plus.

    Les lieux sont cherchés dans une grille de cases d'environ ``rayon_km``,
    pour ne comparer que les cases voisines.
    """

    lieux = [c for c in communes if (c.population or 0) >= pop_min_lieu]
    pas_lat = rayon_km / 111.0
    cases: dict[tuple[int, int], list[InfoCommune]] = defaultdict(list)
    for lieu in lieux:
        pas_lon = pas_lat / max(math.cos(math.radians(lieu.latitude)), 0.1)
        cases[(int(lieu.latitude // pas_lat), int(lieu.longitude // pas_lon))].append(lieu)
    paires: list[Paire] = []
    for origine in communes:
        pas_lon = pas_lat / max(math.cos(math.radians(origine.latitude)), 0.1)
        i, j = int(origine.latitude // pas_lat), int(origine.longitude // pas_lon)
        proches = []
        for di in (-1, 0, 1):
            for dj in (-2, -1, 0, 1, 2):
                for lieu in cases.get((i + di, j + dj), ()):
                    if lieu.code_commune == origine.code_commune:
                        continue
                    d = distance_km(origine, lieu)
                    if d <= rayon_km:
                        proches.append((d, lieu.code_commune))
        paires.extend(Paire(origine.code_commune, code, round(d, 6)) for d, code in sorted(proches))
    return paires


def communes_des_departements(referentiel: Referentiel, departements: tuple[str, ...]) -> list[InfoCommune]:
    return [
        c
        for c in referentiel.communes.values()
        if c.departement in departements or departement_du_code(c.code_commune) in departements
        if c.latitude is not None and c.longitude is not None
    ]


def completer_referentiel(
    referentiel: Referentiel, departements: tuple[str, ...], *, telecharger: Telecharger = telecharger_json
) -> tuple[int, list]:
    """Ajoute les communes manquantes des départements, sans toucher aux connues.

    Les coordonnées des communes déjà connues restent celles qui ont servi au
    cache de trajets.
    """

    nouveau = Referentiel()
    anomalies = completer_departements(nouveau, departements, telecharger=telecharger)
    ajouts = [c for code, c in nouveau.communes.items() if code not in referentiel]
    referentiel.ajouter(ajouts)
    return len(ajouts), anomalies


def chemin_region(racine: Path, departement: str) -> Path:
    return racine / "campagnes" / "trajets" / "region" / f"cache_{departement}.csv"


def precalculer(
    racine: Path,
    departements: tuple[str, ...] = DEPARTEMENTS_ARA,
    *,
    rayon_km: float = 50.0,
    pop_min_lieu: int = 500,
    max_paires: int | None = None,
    hors_ligne: bool = False,
    compter: bool = False,
    recalculer: tuple[str, ...] = (),
    avant: str | None = None,
    origines: tuple[str, ...] = (),
    telecharger: Telecharger = telecharger_json,
    client=None,
    afficher=print,
) -> dict[str, int]:
    """Complète le référentiel, puis calcule les trajets régionaux manquants.

    ``compter`` : complète le référentiel et compte, sans appeler l'IGN.
    ``hors_ligne`` : compte avec le référentiel tel quel, sans aucun appel.
    ``recalculer`` : codes de communes dont tous les trajets (au départ ou à
    l'arrivée) sont recalculés même s'ils sont en cache (route modifiée).
    ``avant`` : date AAAA-MM-JJ ; recalcule aussi les trajets calculés avant.
    ``origines`` : ne calcule que les trajets au départ de ces départements, dans cet ordre
    (les lieux d'arrivée restent ceux de tous les ``departements``) ; sert à partager le
    calcul entre plusieurs machines.
    Le calcul le plus récent l'emporte ensuite partout (``merge_latest``).
    """

    from datetime import UTC, datetime

    from travel_times.config import load_settings
    from travel_times.models import CityRecord
    from travel_times.pipeline import check_shared_ign_settings, compute_missing_routes
    from travel_times.shared_cache import (
        SharedRouteCache,
        merge_latest,
        parse_date,
        read_cache_rows,
    )

    chemin_ref = racine / "campagnes" / "referentiel" / "communes_geo.csv"
    referentiel = Referentiel.charger(chemin_ref)
    if not hors_ligne:
        ajouts, anomalies = completer_referentiel(referentiel, departements, telecharger=telecharger)
        for anomalie in anomalies:
            afficher(f"  ! {anomalie}")
        if anomalies:
            raise RuntimeError("geo.api.gouv.fr incomplet : relancer plus tard")
        if ajouts:
            referentiel.enregistrer(chemin_ref)
        afficher(f"Référentiel : {ajouts} commune(s) ajoutée(s), {len(referentiel)} au total")

    communes = communes_des_departements(referentiel, departements)
    paires = paires_region(communes, rayon_km=rayon_km, pop_min_lieu=pop_min_lieu)
    settings = load_settings(racine / "code" / "temps-trajet" / "config" / "settings.yml")
    check_shared_ign_settings(settings)
    now = datetime.now(UTC)
    connues: dict = {}
    for chemin in [settings.shared_cache.path, *settings.shared_cache.region_paths()]:
        if chemin.exists():
            merge_latest(connues, read_cache_rows(chemin, tolerant=True))
    forcees = set(recalculer)
    inconnues = forcees - {c.code_commune for c in communes}
    if inconnues:
        raise ValueError(f"Commune(s) hors des départements choisis : {', '.join(sorted(inconnues))}")
    limite = datetime.fromisoformat(avant).replace(tzinfo=UTC) if avant else None

    def a_calculer(p: Paire) -> bool:
        if p.origin_insee in forcees or p.destination_insee in forcees:
            return True
        r = connues.get((p.origin_insee, p.destination_insee))
        if r is None or not r.fresh(now, settings.shared_cache.max_age_years):
            return True
        return limite is not None and parse_date(r.calculated_at) < limite

    manquantes = [p for p in paires if a_calculer(p)]
    debit = settings.ign.rate_limit_per_sec
    bilan = {"communes": len(communes), "paires": len(paires), "deja_connues": len(paires) - len(manquantes),
             "manquantes": len(manquantes), "calculees": 0, "echecs": 0}
    afficher(
        f"{len(communes)} communes, {len(paires)} paires à {rayon_km:g} km au plus vers les lieux "
        f"de {pop_min_lieu} habitants ou plus ; déjà connues : {bilan['deja_connues']} ; "
        f"à calculer : {len(manquantes)} (environ {len(manquantes) / debit / 3600:.1f} h à {debit:g} requêtes/s)"
    )
    if hors_ligne or compter or not manquantes:
        return bilan
    if origines:
        inconnus = set(origines) - set(departements)
        if inconnus:
            raise ValueError(f"Département(s) d'origine hors des départements choisis : {', '.join(sorted(inconnus))}")
        manquantes = [p for p in manquantes if departement_du_code(p.origin_insee) in origines]
        afficher(f"Origines {','.join(origines)} : {len(manquantes)} trajet(s) à calculer")
    a_faire = manquantes[:max_paires] if max_paires else manquantes
    settings.runtime.mode = "ign"
    settings.runtime.allow_network = True
    villes = {
        c.code_commune: CityRecord(insee_code=c.code_commune, name=c.nom_commune, commune_type="",
                                   lat=c.latitude, lon=c.longitude, population=c.population,
                                   geocode_status="ok")
        for c in communes
    }
    par_departement: dict[str, list[Paire]] = defaultdict(list)
    for p in a_faire:
        par_departement[departement_du_code(p.origin_insee)].append(p)
    ordre = [d for d in origines if d in par_departement] if origines else sorted(par_departement)
    for departement in ordre:
        lot = par_departement[departement]
        afficher(f"Département {departement} : {len(lot)} trajet(s)…")

        total = len(lot)

        def suivre(ok: int, ko: int, total: int = total) -> None:
            if (ok + ko) % 1000 == 0:
                afficher(f"  {ok + ko}/{total} ({ko} échec(s))")

        with SharedRouteCache(settings.shared_cache.region_dir / f"cache_{departement}.csv", None,
                              max_age_years=settings.shared_cache.max_age_years) as cache:
            ok, ko = compute_missing_routes(lot, villes, cache, settings, client=client, progress=suivre)
        bilan["calculees"] += ok
        bilan["echecs"] += ko
    afficher(f"Terminé : {bilan['calculees']} trajet(s) calculé(s), {bilan['echecs']} échec(s) "
             f"(relancer la commande pour reprendre ou réessayer).")
    return bilan
