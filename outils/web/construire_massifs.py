#!/usr/bin/env python3
"""Construit ``web/donnees/massifs.json`` : massifs montagneux et routes qui les traversent.

Repère visuel pour la carte de l'étape 2 (aucun effet sur le calcul) : voir si
le trait entre une commune et son lieu de formation franchit un massif, et si
une route y passe.

- **Massif** : zone qui domine d'au moins ``HAUTEUR`` mètres le fond de vallée
  le plus bas à ``RAYON_KM`` à la ronde, et au-dessus de ``ALTITUDE_MIN``. Avec ce
  critère, une vallée (Maurienne, Grésivaudan) sépare deux massifs et un plateau
  habité (Velay) n'en est pas un. Altitudes : IGN, service WMS de la Géoplateforme.
- **Routes** : tronçons d'importance 1 à 3 de la BD CARTO (IGN), coupés aux massifs.
  Les plus petites routes n'y sont pas : l'absence de trait ne prouve rien.
- **Noms** : placés à la main dans ``NOMS``.

Le relief ne change pas : à relancer seulement si le référentiel couvre une
nouvelle région (environ une minute, avec réseau).

Usage : ``pip install numpy scipy contourpy shapely`` puis
``python3 outils/web/construire_massifs.py``.
"""

from __future__ import annotations

import csv
import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import contourpy
import numpy as np
from scipy import ndimage
from shapely import STRtree, transform
from shapely.geometry import LineString, MultiPoint, Point, Polygon, box
from shapely.ops import linemerge, unary_union

RACINE = Path(__file__).resolve().parents[2]
SORTIE = RACINE / "web" / "donnees" / "massifs.json"

PAS = 400  # mètres Mercator par pixel (environ 280 m sur le terrain)
RAYON_KM = 5.6
HAUTEUR = 300
ALTITUDE_MIN = 500
MARGE_KM = 15  # autour des communes du référentiel
SURFACE_MIN_KM2 = 25
TAILLE_PAGE = 5000  # maximum du service WFS
R = 6378137.0

NOMS = [
    ("Vercors", 44.95, 5.45), ("Chartreuse", 45.36, 5.82), ("Bauges", 45.66, 6.15), ("Belledonne", 45.22, 6.05),
    ("Écrins", 44.92, 6.30), ("Vanoise", 45.38, 6.75), ("Beaufortain", 45.68, 6.62), ("Mont-Blanc", 45.86, 6.86),
    ("Aravis", 45.92, 6.47), ("Chablais", 46.24, 6.62), ("Grandes Rousses", 45.13, 6.13), ("Lauzière", 45.47, 6.37),
    ("Haut-Jura", 46.28, 5.95), ("Bugey", 45.92, 5.75), ("Diois", 44.62, 5.50), ("Baronnies", 44.28, 5.40),
    ("Monts du Forez", 45.62, 3.82), ("Livradois", 45.50, 3.63), ("Pilat", 45.37, 4.58), ("Monts de la Madeleine", 46.08, 3.83),
    ("Monts du Lyonnais", 45.68, 4.50), ("Beaujolais", 46.10, 4.53), ("Monts Dore", 45.53, 2.82), ("Chaîne des Puys", 45.78, 2.96),
    ("Monts du Cantal", 45.08, 2.75), ("Margeride", 44.98, 3.35), ("Mézenc", 44.92, 4.20), ("Tanargue", 44.62, 4.12),
    ("Cézallier", 45.33, 2.97),
]


def vers_mercator(xy: np.ndarray) -> np.ndarray:
    return np.column_stack([np.radians(xy[:, 0]) * R, R * np.log(np.tan(np.pi / 4 + np.radians(xy[:, 1]) / 2))])


def vers_degres(xy: np.ndarray) -> np.ndarray:
    return np.column_stack([np.degrees(xy[:, 0] / R), np.degrees(2 * np.arctan(np.exp(xy[:, 1] / R)) - np.pi / 2)])


def telecharger(url: str, params: dict) -> bytes:
    adresse = f"{url}?{urllib.parse.urlencode(params)}"
    for essai in range(5):
        try:
            with urllib.request.urlopen(adresse, timeout=60) as reponse:
                return reponse.read()
        except (urllib.error.URLError, TimeoutError):
            if essai == 4:
                raise
            time.sleep(2**essai)
    raise AssertionError


def zone_etude():
    """Communes du référentiel et leurs alentours, en Mercator."""

    with (RACINE / "campagnes" / "referentiel" / "communes_geo.csv").open(encoding="utf-8") as f:
        points = np.array([(float(l["longitude"]), float(l["latitude"])) for l in csv.DictReader(f)])
    facteur = 1 / math.cos(math.radians(points[:, 1].mean()))
    return MultiPoint(vers_mercator(points)).buffer(MARGE_KM * 1000 * facteur), facteur


def altitudes(x0: float, y0: float, largeur: int, hauteur: int) -> np.ndarray:
    donnees = telecharger("https://data.geopf.fr/wms-r", {
        "SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": "GetMap", "LAYERS": "ELEVATION.ELEVATIONGRIDCOVERAGE", "STYLES": "",
        "CRS": "EPSG:3857", "BBOX": f"{x0},{y0},{x0 + largeur * PAS},{y0 + hauteur * PAS}",
        "WIDTH": largeur, "HEIGHT": hauteur, "FORMAT": "image/x-bil;bits=32",
    })
    return np.frombuffer(donnees, "<f4").reshape(hauteur, largeur)[::-1]  # première ligne au sud


def massifs(zone, facteur: float) -> list[Polygon]:
    marge = 2 * RAYON_KM * 1000 * facteur
    x0, y0, x1, y1 = zone.bounds
    x0, y0 = math.floor((x0 - marge) / PAS) * PAS, math.floor((y0 - marge) / PAS) * PAS
    alt = altitudes(x0, y0, math.ceil((x1 + marge - x0) / PAS), math.ceil((y1 + marge - y0) / PAS))
    absent = alt < -100  # hors de France
    proche = ndimage.distance_transform_edt(absent, return_distances=False, return_indices=True)
    lisse = ndimage.gaussian_filter(alt[tuple(proche)], 2)
    rayon = round(RAYON_KM * 1000 * facteur / PAS)
    gy, gx = np.ogrid[-rayon : rayon + 1, -rayon : rayon + 1]
    fond = ndimage.gaussian_filter(ndimage.minimum_filter(lisse, footprint=np.hypot(gx, gy) <= rayon), rayon / 2)
    relief = np.where(absent, 0, lisse - fond)
    niveau = ndimage.gaussian_filter(np.minimum(relief - HAUTEUR, lisse - ALTITUDE_MIN), 2)

    surface_min = SURFACE_MIN_KM2 * 1e6 * facteur**2
    generateur = contourpy.contour_generator(z=niveau, fill_type="OuterOffset")
    retenus = []
    for points, debuts in zip(*generateur.filled(0, 1e9)):
        anneaux = [points[a:b] * PAS + (x0 + PAS / 2, y0 + PAS / 2) for a, b in zip(debuts, debuts[1:])]
        trous = [t for t in anneaux[1:] if Polygon(t).area > surface_min / 2]
        forme = Polygon(anneaux[0], trous).simplify(PAS).buffer(0).intersection(zone)
        retenus += [p for p in getattr(forme, "geoms", [forme]) if isinstance(p, Polygon) and p.area > surface_min]
    return retenus


def troncons(cadre: tuple[float, float, float, float]) -> dict[str, list]:
    """Routes d'importance 1 à 3 dans un cadre (degrés), sans doublon grâce à l'identifiant."""

    routes, debut = {}, 0
    while True:
        page = json.loads(telecharger("https://data.geopf.fr/wfs/ows", {
            "SERVICE": "WFS", "VERSION": "2.0.0", "REQUEST": "GetFeature", "TYPENAMES": "BDCARTO_V5:troncon_de_route",
            "PROPERTYNAME": "geometrie,importance", "OUTPUTFORMAT": "application/json", "SORTBY": "cleabs",
            "COUNT": TAILLE_PAGE, "STARTINDEX": debut,
            "CQL_FILTER": "importance IN ('1','2','3') AND BBOX(geometrie,{},{},{},{},'EPSG:4326')".format(*cadre),
        }))["features"]
        routes.update((f["id"], f["geometry"]["coordinates"]) for f in page)
        if len(page) < TAILLE_PAGE:
            return routes
        debut += TAILLE_PAGE


def routes_dans(formes: list[Polygon]) -> list[LineString]:
    pas = 0.5
    arbre = STRtree(formes)
    x0, y0, x1, y1 = unary_union(formes).bounds
    cadres = [
        (x, y, x + pas, y + pas)
        for x in np.arange(math.floor(x0 / pas) * pas, x1, pas) for y in np.arange(math.floor(y0 / pas) * pas, y1, pas)
        if len(arbre.query(box(x, y, x + pas, y + pas), predicate="intersects"))
    ]
    toutes: dict[str, list] = {}
    with ThreadPoolExecutor(6) as executeur:
        for lot in executeur.map(troncons, cadres):
            toutes.update(lot)
    lignes = [LineString(c) for c in toutes.values()]
    morceaux = []
    for i_ligne, i_forme in zip(*arbre.query(lignes, predicate="intersects")):
        coupe = lignes[i_ligne].intersection(formes[i_forme])
        morceaux += [g for g in getattr(coupe, "geoms", [coupe]) if isinstance(g, LineString)]
    fusion = linemerge(morceaux)
    simples = [l.simplify(0.0005) for l in getattr(fusion, "geoms", [fusion])]
    return [l for l in simples if l.length > 0.004]


def plat(coordonnees, decimales: int) -> list[float]:
    """[lat, lon, lat, lon…] : plus court que des paires."""
    return [round(float(v), decimales) for lon, lat in coordonnees for v in (lat, lon)]


def main() -> None:
    zone, facteur = zone_etude()
    formes = [transform(p, vers_degres) for p in massifs(zone, facteur)]
    lignes = routes_dans(formes)
    for nom, lat, lon in NOMS:
        if not any(p.distance(Point(lon, lat)) < 0.03 for p in formes):
            print(f"Attention : « {nom} » est loin de tout massif tracé.")
    contenu = {
        "source": "IGN : altitudes de la Géoplateforme et BD CARTO, Licence Ouverte 2.0",
        "massifs": [[plat(a.coords, 3) for a in (p.exterior, *p.interiors)] for p in formes],
        "routes": [plat(l.coords, 4) for l in lignes],
        "noms": [list(n) for n in NOMS],
    }
    SORTIE.write_text(json.dumps(contenu, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{len(formes)} massifs, {len(lignes)} routes : {SORTIE.stat().st_size // 1024} Ko")


if __name__ == "__main__":
    main()
