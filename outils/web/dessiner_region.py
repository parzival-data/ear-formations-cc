#!/usr/bin/env python3
"""Dessine l'illustration d'en-tête de la page : `web/images/region.svg`.

Chaque point est une commune d'Auvergne-Rhône-Alpes à sa vraie place
(`web/donnees/communes.json`). Le reste est inventé : une commune sur cinq,
tirée d'après son code, est reliée au plus proche de quelques lieux espacés.
Ce n'est ni une liste réelle ni un résultat du calcul.

Usage : ``python3 outils/web/dessiner_region.py`` (même résultat à chaque fois).
Couleurs : voir la charte, `04-outils/charte-graphique.md`.
"""

from __future__ import annotations

import json
import math
import zlib
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web"
LARGEUR = 1000
ECART_LIEUX_KM = 38
COMMUNE, LIEU, FOND = "#a9c8ee", "#ff874d", "#0b2b52"


def distance_km(a: dict, b: dict) -> float:
    kx = math.cos(math.radians((a["lat"] + b["lat"]) / 2))
    return 111.2 * math.hypot(a["lat"] - b["lat"], (a["lon"] - b["lon"]) * kx)


def choisir_lieux(communes: list[dict]) -> list[dict]:
    """Les communes les plus peuplées, à bonne distance les unes des autres."""

    lieux: list[dict] = []
    for c in sorted(communes, key=lambda c: (-(c["pop"] or 0), c["code"])):
        if (c["pop"] or 0) < 2500:
            break
        if all(distance_km(c, lieu) >= ECART_LIEUX_KM for lieu in lieux):
            lieux.append(c)
    return lieux


def dessiner(communes: list[dict]) -> str:
    lats, lons = [c["lat"] for c in communes], [c["lon"] for c in communes]
    kx = math.cos(math.radians((min(lats) + max(lats)) / 2))
    marge = 16
    echelle = (LARGEUR - 2 * marge) / ((max(lons) - min(lons)) * kx)
    hauteur = round((max(lats) - min(lats)) * echelle + 2 * marge)

    def point(c: dict) -> tuple[int, int]:
        return (round(marge + (c["lon"] - min(lons)) * kx * echelle),
                round(marge + (max(lats) - c["lat"]) * echelle))

    lieux = choisir_lieux(communes)
    codes_lieux = {c["code"] for c in lieux}
    tirees = [c for c in communes if c["code"] not in codes_lieux and zlib.crc32(c["code"].encode()) % 5 == 0]
    traits: dict[str, list[dict]] = {c["code"]: [] for c in lieux}
    for c in tirees:
        traits[min(lieux, key=lambda lieu: distance_km(c, lieu))["code"]].append(c)

    def points(liste: list[dict]) -> str:
        return "".join("M{} {}h0".format(*point(c)) for c in liste)

    codes_tires = {c["code"] for c in tirees}
    autres = [c for c in communes if c["code"] not in codes_tires | codes_lieux]
    # Les lieux s'allument d'ouest en est, puis leurs traits partent vers les communes.
    ordre = sorted(lieux, key=lambda c: c["lon"])
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {LARGEUR} {hauteur}">',
        "<style>.t{stroke-dasharray:1;animation:t 1.1s ease-out var(--d) backwards}@keyframes t{from{stroke-dashoffset:1}to{stroke-dashoffset:0}}"
        "@media (prefers-reduced-motion:reduce){.t{animation:none}}</style>",
        f'<g fill="none" stroke="{COMMUNE}" stroke-linecap="round">',
        f'<path stroke-width="3" stroke-opacity=".45" d="{points(autres)}"/>',
    ]
    for rang, lieu in enumerate(ordre):
        x, y = point(lieu)
        lignes = "".join('<path class="t" pathLength="1" d="M{} {}L{} {}"/>'.format(x, y, *point(c)) for c in traits[lieu["code"]])
        svg.append(f'<g style="--d:{0.2 + rang * 0.05:.2f}s" stroke-width="1.3" stroke-opacity=".5">{lignes}</g>')
    svg.append(f'<path stroke-width="6" d="{points(tirees)}"/></g>')
    svg.append(f'<g fill="{LIEU}" stroke="{FOND}" stroke-width="4">'
               + "".join('<circle cx="{}" cy="{}" r="11"/>'.format(*point(c)) for c in ordre) + "</g></svg>\n")
    return "\n".join(svg)


if __name__ == "__main__":
    toutes = json.loads((WEB / "donnees" / "communes.json").read_text(encoding="utf-8"))
    sortie = WEB / "images" / "region.svg"
    sortie.parent.mkdir(exist_ok=True)
    sortie.write_text(dessiner(toutes), encoding="utf-8", newline="\n")
    print(f"{sortie} : {sortie.stat().st_size // 1024} Ko")
