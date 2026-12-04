"""Heuristique k-médoïdes avec capacités et transport optimal (en cours).

Seule l'étape d'affectation à sessions fixées est codée : :mod:`reseau` (flot
de coût minimal) et :mod:`reaffectation` (réparation des communes à 2 CC,
exports). Conception complète : ``04-outils/conception-kmedoides-transport.md``.
"""

from cc_formation_optimizer.heuristique_transport.reaffectation import (
    Reaffectation,
    ecrire_reaffectation,
    modifier_sessions,
    reaffecter,
    sessions_depuis_solution,
)
from cc_formation_optimizer.heuristique_transport.reseau import ResultatFlot, SessionFixe, resoudre_flot

__all__ = [
    "Reaffectation",
    "ResultatFlot",
    "SessionFixe",
    "ecrire_reaffectation",
    "modifier_sessions",
    "reaffecter",
    "resoudre_flot",
    "sessions_depuis_solution",
]
