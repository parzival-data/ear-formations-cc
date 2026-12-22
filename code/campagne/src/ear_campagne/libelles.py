"""Libelles metier uniques, partages par le formulaire, le rapport et la page web.

Regle (D-026) : l'utilisateur ne voit jamais T, Q, L, f, k, B ni les poids.
"""

from __future__ import annotations

LIBELLES: dict[str, str] = {
    "annee": "Année de l'EAR",
    "fichier": "Fichier des communes",
    "T": "Trajet maximal vers le lieu de formation (minutes)",
    "Q": "Nombre maximal de coordonnateurs par session",
    "L": "Nombre minimal de coordonnateurs par session",
    "f": "Nombre maximal de sessions pour les communes PC",
    "k": "Nombre maximal de sessions pour les communes TPC",
    "B": "Nombre total de sessions (PC + TPC)",
    "lieux_imposes": "Lieux de formation imposés",
    "remarque": "Remarque",
}

VALEURS_PAR_DEFAUT: dict[str, int] = {"T": 60, "Q": 14, "L": 6, "f": 50, "k": 5}

SOURCES_POPULATION = {
    "fichier": "fichier fourni",
    "geo.api.gouv.fr": "geo.api.gouv.fr (population municipale la plus récente)",
}
