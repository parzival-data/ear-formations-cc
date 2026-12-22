"""Lieux de formation imposés par l'équipe métier (contrainte C-10 du modèle).

Bibliothèque standard seulement. Les contrôles se font avant le calcul : un
lieu impossible doit donner un message clair tout de suite, pas un échec du
solveur vingt minutes plus tard.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ear_campagne.communes import Anomalie
from ear_campagne.referentiel import CommuneEnrichie

RE_LIEU = re.compile(r"^(\d{5}|2[AB]\d{3})(?::(PC|TPC))?$")


@dataclass(frozen=True)
class LieuImpose:
    """Au moins une session dans cette commune ; ``type`` vide : au choix du calcul."""

    code: str
    type: str | None = None

    @classmethod
    def lire(cls, texte: str) -> LieuImpose:
        """``38185``, ``38185:PC`` ou ``38185:TPC``."""

        trouve = RE_LIEU.fullmatch(texte.strip().upper())
        if not trouve:
            raise ValueError(f"lieu « {texte} » invalide : code commune attendu, suivi si besoin de :PC ou :TPC")
        return cls(trouve[1], trouve[2])

    def __str__(self) -> str:
        return self.code + (f":{self.type}" if self.type else "")


def _cout_pc(population: int, regles: dict) -> int:
    for bande in regles["eligibility_costs"]["population_bands"]:
        if population >= bande["min"] and (bande["max"] is None or population <= bande["max"]):
            return bande["e_PC"]
    return 0


def trop_petite_pour_pc(commune: CommuneEnrichie, regles: dict) -> bool:
    return _cout_pc(commune.population, regles) >= regles["eligibility_costs"]["infinity"]


def controler_lieux(
    lieux: list[LieuImpose], communes: list[CommuneEnrichie], regles: dict, f: int, k: int
) -> list[Anomalie]:
    """Contrôles possibles avant les trajets. ``regles`` : section ``parameters`` de la configuration."""

    par_code = {c.code_commune: c for c in communes}
    anomalies: list[Anomalie] = []
    types: dict[str, set[str | None]] = {}
    for lieu in lieux:
        commune = par_code.get(lieu.code)
        if commune is None:
            anomalies.append(Anomalie(f"lieu imposé {lieu.code} : commune absente du fichier"))
            continue
        petite = trop_petite_pour_pc(commune, regles)
        if lieu.type == "PC" and petite:
            anomalies.append(Anomalie(f"lieu imposé {commune.nom_commune} ({lieu.code}) : commune trop petite "
                                      f"({commune.population} habitants) pour une session PC ; possible en TPC"))
        types.setdefault(lieu.code, set()).add("TPC" if petite else lieu.type)
    for code, demandes in types.items():
        if {"PC", "TPC"} <= demandes and par_code[code].categorie == "TPC":
            anomalies.append(Anomalie(f"lieu imposé {par_code[code].nom_commune} ({code}) : une commune TPC "
                                      "n'accueille qu'une session, pas une PC et une TPC"))
    n_pc = sum("PC" in t for t in types.values())
    n_tpc = sum("TPC" in t for t in types.values())
    total = sum(max(1, len(t - {None})) for t in types.values())
    for nombre, maximum, nom in ((n_pc, f, "sessions PC"), (n_tpc, k, "sessions TPC"), (total, f + k, "sessions")):
        if nombre > maximum:
            anomalies.append(Anomalie(f"{nombre} {nom} imposées pour {maximum} au plus"))
            break
    return anomalies


def controler_portee(
    lieux: list[LieuImpose], communes: list[CommuneEnrichie], paires: list[tuple[str, str, int]],
    regles: dict, T: int, L: int,
) -> list[Anomalie]:
    """Assez de coordonnateurs à ``T`` minutes de chaque lieu imposé pour atteindre le minimum ?"""

    par_code = {c.code_commune: c for c in communes}
    compte = regles["cc_count"]
    anomalies = []
    for lieu in lieux:
        commune = par_code[lieu.code]
        tpc = lieu.type == "TPC" or trop_petite_pour_pc(commune, regles)
        proches = {o for o, d, minutes in paires if d == lieu.code and minutes <= T}
        cc = sum(compte["below_or_equal"] if par_code[o].population <= compte["threshold_population"] else compte["above"]
                 for o in proches if not tpc or par_code[o].categorie == "TPC")
        if cc < L:
            anomalies.append(Anomalie(
                f"lieu imposé {commune.nom_commune} ({lieu.code}) : {cc} coordonnateur(s){' TPC' if tpc else ''} à {T} min "
                f"ou moins, il en faut {L} pour ouvrir une session"))
    return anomalies
