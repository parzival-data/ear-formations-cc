#!/usr/bin/env python3
"""Construit ``web/donnees/massifs.json`` : lignes de crête qui coupent le passage.

Repère visuel pour la carte de l'étape 2 (aucun effet sur le calcul) : quelques
traits épais là où la montagne sépare deux côtés, interrompus là où une route passe.

- **Crêtes** : choisies à la main dans ``CRETES`` (quelques points de passage par
  massif), puis calées sur le relief : le tracé suit les points les plus hauts
  entre deux points de passage. Altitudes : IGN, service WMS de la Géoplateforme.
- **Coupures** : le trait s'arrête de part et d'autre de chaque route d'importance
  1 à 3 de la BD CARTO (IGN) qui franchit la crête, par un col ou un tunnel. Les
  plus petites routes ne coupent pas le trait : zoomer sur le fond de carte.

Le relief ne change pas : à relancer seulement pour ajouter une crête ou une
région (environ une minute, avec réseau).

Usage : ``pip install numpy scipy scikit-image shapely`` puis
``python3 outils/web/construire_massifs.py``.
"""

from __future__ import annotations

import http.client
import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from scipy import ndimage
from shapely import STRtree
from shapely.geometry import LineString, box
from shapely.ops import unary_union
from skimage.graph import route_through_array

RACINE = Path(__file__).resolve().parents[2]
SORTIE = RACINE / "web" / "donnees" / "massifs.json"

PAS = 400  # mètres Mercator par pixel (environ 280 m sur le terrain)
ACCROCHE = 6  # pixels : un point de passage est déplacé sur le sommet voisin
DEMI_COUPURE = 0.013  # degrés (environ 1,2 km) laissés libres de chaque côté d'une route
LONGUEUR_MIN = 0.05  # degrés : un reste plus court est effacé
TAILLE_PAGE = 5000  # maximum du service WFS
R = 6378137.0

# Points de passage (latitude, longitude) de chaque crête.
CRETES = {
    "Haut-Jura": [(46.42, 6.08), (46.27, 5.94), (46.13, 5.86)],
    "Grand Colombier": [(46.03, 5.77), (45.90, 5.76)],
    "Bugey ouest": [(46.12, 5.55), (46.02, 5.50), (45.94, 5.47)],
    "Bugey sud": [(45.92, 5.58), (45.80, 5.62)],
    "Gros Foug": [(45.92, 5.87), (45.78, 5.87)],
    "Mont du Chat": [(45.70, 5.83), (45.50, 5.79)],
    "Chartreuse": [(45.465, 5.927), (45.308, 5.855), (45.235, 5.765)],
    "Vercors est": [(45.148, 5.638), (44.995, 5.568), (44.87, 5.526), (44.76, 5.46)],
    "Vercors ouest": [(45.02, 5.18), (44.89, 5.24), (44.85, 5.22)],
    "Dévoluy": [(44.775, 5.84), (44.73, 5.80), (44.627, 5.935)],
    "Bauges ouest": [(45.80, 6.10), (45.68, 5.98), (45.61, 5.97)],
    "Bauges est": [(45.71, 6.31), (45.655, 6.24), (45.56, 6.16)],
    "Aravis": [(45.956, 6.555), (45.80, 6.42)],
    "Bornes": [(46.00, 6.47), (45.975, 6.33), (45.83, 6.285)],
    "Chablais est": [(46.353, 6.73), (46.25, 6.80), (46.16, 6.82)],
    "Chablais ouest": [(46.28, 6.56), (46.19, 6.61), (46.11, 6.60)],
    "Aiguilles Rouges": [(46.025, 6.85), (45.934, 6.838)],
    "Mont-Blanc": [(45.995, 7.01), (45.935, 6.97), (45.833, 6.865), (45.745, 6.75)],
    "Beaufortain": [(45.62, 6.505), (45.66, 6.69), (45.74, 6.77)],
    "Belledonne": [(45.125, 5.90), (45.171, 5.992), (45.219, 6.068), (45.44, 6.17)],
    "Lauzière": [(45.56, 6.37), (45.465, 6.375)],
    "Vanoise": [(45.41, 6.43), (45.27, 6.43), (45.27, 6.63), (45.287, 6.757), (45.405, 6.827), (45.417, 7.03)],
    "Bellecôte": [(45.49, 6.77), (45.528, 6.86)],
    "Grandes Rousses": [(45.19, 6.16), (45.12, 6.127)],
    "Arves": [(45.22, 6.30), (45.126, 6.336), (45.064, 6.408), (45.115, 6.565)],
    "Taillefer": [(45.04, 5.92), (44.93, 5.93)],
    "Écrins": [(45.00, 6.28), (44.922, 6.36), (44.83, 6.33), (44.857, 6.197), (44.95, 6.10)],
    "Saoû": [(44.66, 5.20), (44.64, 5.08)],
    "Diois sud": [(44.54, 5.20), (44.50, 5.40), (44.53, 5.60)],
    "Baronnies": [(44.269, 5.565), (44.207, 5.46)],
    "Ventoux": [(44.174, 5.278), (44.16, 5.45)],
    "Beaujolais": [(46.205, 4.48), (46.08, 4.55), (45.98, 4.50)],
    "Monts du Lyonnais": [(45.72, 4.56), (45.62, 4.52)],
    "Pilat": [(45.42, 4.65), (45.385, 4.57), (45.33, 4.50)],
    "Vivarais": [(45.20, 4.45), (45.08, 4.35), (44.905, 4.187), (44.76, 4.10)],
    "Tanargue": [(44.65, 4.03), (44.60, 4.16)],
    "Boutières": [(44.80, 4.33), (44.74, 4.47)],
    "Mont Lozère": [(44.43, 3.66), (44.43, 3.84)],
    "Monts de la Madeleine": [(46.15, 3.80), (45.98, 3.85)],
    "Bois Noirs": [(45.94, 3.66), (45.89, 3.75)],
    "Forez": [(45.80, 3.76), (45.65, 3.81), (45.47, 3.88)],
    "Livradois": [(45.55, 3.62), (45.42, 3.62)],
    "Margeride": [(45.02, 3.32), (44.70, 3.48)],
    "Chaîne des Puys": [(45.86, 2.96), (45.68, 2.95)],
    "Monts Dore": [(45.62, 2.84), (45.528, 2.81)],
    "Cantal": [(45.13, 2.60), (45.11, 2.68), (45.058, 2.76)],
}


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
        except (urllib.error.URLError, http.client.HTTPException, OSError):
            if essai == 4:
                raise
            time.sleep(2**essai)
    raise AssertionError


def altitudes(x0: float, y0: float, largeur: int, hauteur: int) -> np.ndarray:
    donnees = telecharger("https://data.geopf.fr/wms-r", {
        "SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": "GetMap", "LAYERS": "ELEVATION.ELEVATIONGRIDCOVERAGE", "STYLES": "",
        "CRS": "EPSG:3857", "BBOX": f"{x0},{y0},{x0 + largeur * PAS},{y0 + hauteur * PAS}",
        "WIDTH": largeur, "HEIGHT": hauteur, "FORMAT": "image/x-bil;bits=32",
    })
    return np.frombuffer(donnees, "<f4").reshape(hauteur, largeur)[::-1]  # première ligne au sud


def tracer_cretes() -> list[LineString]:
    """Relie les points de passage en restant sur les hauteurs, en degrés (lon, lat)."""

    passages = {nom: vers_mercator(np.array([(lon, lat) for lat, lon in p])) for nom, p in CRETES.items()}
    tous = np.vstack(list(passages.values()))
    marge = 20000
    x0, y0 = tous.min(axis=0) - marge
    largeur, hauteur = (math.ceil(v) for v in (tous.max(axis=0) + marge - (x0, y0)) / PAS)
    alt = np.maximum(altitudes(x0, y0, largeur, hauteur), 0)  # hors de France : absent (-99999)
    alt = ndimage.gaussian_filter(alt, 1)
    sommet = ndimage.maximum_filter(alt, size=25)
    cout = np.exp((sommet - alt) / 200)

    lignes = []
    for points in passages.values():
        pixels = []
        for x, y in points:
            j, i = int((x - x0) / PAS), int((y - y0) / PAS)
            fenetre = alt[i - ACCROCHE : i + ACCROCHE + 1, j - ACCROCHE : j + ACCROCHE + 1]
            di, dj = np.unravel_index(fenetre.argmax(), fenetre.shape)
            pixels.append((i - ACCROCHE + di, j - ACCROCHE + dj))
        chemin = []
        for depart, arrivee in zip(pixels, pixels[1:]):
            chemin += route_through_array(cout, depart, arrivee, geometric=True)[0]
        lisse = ndimage.gaussian_filter1d(np.array(chemin, float), 6, axis=0, mode="nearest")
        lignes.append(LineString(vers_degres(lisse[:, ::-1] * PAS + (x0 + PAS / 2, y0 + PAS / 2))))
    return lignes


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


def couper(cretes: list[LineString]) -> list[LineString]:
    """Interrompt chaque crête là où une route la franchit."""

    pas = 0.25
    arbre = STRtree(cretes)
    x0, y0, x1, y1 = unary_union(cretes).bounds
    cadres = [
        (x, y, x + pas, y + pas)
        for x in np.arange(math.floor(x0 / pas) * pas, x1, pas) for y in np.arange(math.floor(y0 / pas) * pas, y1, pas)
        if len(arbre.query(box(x, y, x + pas, y + pas), predicate="intersects"))
    ]
    routes: dict[str, list] = {}
    with ThreadPoolExecutor(6) as executeur:
        for lot in executeur.map(troncons, cadres):
            routes.update(lot)
    lignes = [LineString(c) for c in routes.values()]
    passages: dict[int, list] = {}
    for i_ligne, i_crete in zip(*arbre.query(lignes, predicate="intersects")):
        passages.setdefault(i_crete, []).append(lignes[i_ligne].intersection(cretes[i_crete]).buffer(DEMI_COUPURE))
    morceaux = []
    for i, crete in enumerate(cretes):
        reste = crete.difference(unary_union(passages[i])) if i in passages else crete
        morceaux += [m.simplify(0.001) for m in getattr(reste, "geoms", [reste]) if m.length > LONGUEUR_MIN]
    return morceaux


def plat(coordonnees, decimales: int) -> list[float]:
    """[lat, lon, lat, lon…] : plus court que des paires."""
    return [round(float(v), decimales) for lon, lat in coordonnees for v in (lat, lon)]


def main() -> None:
    lignes = couper(tracer_cretes())
    contenu = {
        "source": "IGN : altitudes de la Géoplateforme et BD CARTO, Licence Ouverte 2.0",
        "cretes": [plat(l.coords, 3) for l in lignes],
    }
    SORTIE.write_text(json.dumps(contenu, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{len(CRETES)} crêtes, {len(lignes)} traits : {SORTIE.stat().st_size // 1024} Ko")


if __name__ == "__main__":
    main()
