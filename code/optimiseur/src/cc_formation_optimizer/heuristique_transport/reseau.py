"""Affectation des CC à des sessions fixées par un flot de coût minimal.

Les sessions (pivot, type) étant connues, le trajet ($q_i \\tau_{ij}$) et la
mixité (1 par CC TPC dans une session PC) sont linéaires par CC : le reste du
problème est un problème de transport, résolu à l'optimum par
``SimpleMinCostFlow`` d'OR-Tools. Voir ``04-outils/conception-kmedoides-transport.md``.

Réseau (un nœud par commune et par session) :

- commune ``i`` → session ``s`` si le trajet est admissible (``a_ij``), la
  paire compatible (``b_ij``) et si ``i`` n'est pas une PC envoyée en session
  TPC (C-08). Coût par CC : ``w_t * tau_ij`` (+ ``w_m`` si une TPC va en
  session PC) ;
- borne basse ``L`` : la session demande ``L`` CC, l'arc session → puits a la
  capacité ``Q - L`` (transformation classique, le flot d'OR-Tools n'a pas de
  borne basse) ;
- arcs de secours pour que le flot soit toujours faisable : commune →
  « non affectée » (coût ``PENALITE_NON_AFFECTE``) et source de secours →
  session (coût ``PENALITE_DEFICIT``, session sous-remplie).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ortools.graph.python import min_cost_flow

from cc_formation_optimizer.config import OptimizerConfig
from cc_formation_optimizer.parameters import DerivedParameters

PENALITE_DEFICIT = 10**8
"""Coût d'une CC manquante pour atteindre ``L`` (bien au-dessus de tout coût réel)."""

PENALITE_NON_AFFECTE = 10**10
"""Coût d'une CC non affectée (au-dessus d'un déficit : on affecte d'abord)."""


class ErreurFlot(RuntimeError):
    """Le flot n'a pas pu être résolu (ne devrait pas arriver grâce aux arcs de secours)."""


@dataclass(frozen=True)
class SessionFixe:
    """Session ouverte, fixée avant l'affectation.

    Attributes
    ----------
    id_session : str
        Identifiant repris dans les exports.
    pivot_id : str
        Code de la commune pivot.
    type_session : str
        ``PC`` ou ``TPC``.
    """

    id_session: str
    pivot_id: str
    type_session: str


@dataclass
class ResultatFlot:
    """Résultat brut d'un flot (une commune à 2 CC peut y être coupée).

    Attributes
    ----------
    flux : dict[str, dict[str, int]]
        CC envoyées par chaque commune vers chaque session.
    non_affectees : dict[str, int]
        CC sans session admissible ni place.
    deficits : dict[str, int]
        CC manquantes pour atteindre ``L``, par session.
    cout_total : int
        Coût optimal du flot, pénalités comprises.
    """

    flux: dict[str, dict[str, int]] = field(default_factory=dict)
    non_affectees: dict[str, int] = field(default_factory=dict)
    deficits: dict[str, int] = field(default_factory=dict)
    cout_total: int = 0

    def communes_coupees(self) -> list[str]:
        """Communes dont les CC sont réparties sur plusieurs destinations."""

        coupees = []
        for commune_id, par_session in self.flux.items():
            destinations = len(par_session) + (1 if self.non_affectees.get(commune_id) else 0)
            if destinations > 1:
                coupees.append(commune_id)
        return sorted(coupees)


def cout_arc(
    commune_id: str,
    session: SessionFixe,
    derived: DerivedParameters,
    config: OptimizerConfig,
) -> int | None:
    """Coût par CC de l'affectation de ``commune_id`` à ``session``, ``None`` si interdite.

    Parameters
    ----------
    commune_id : str
        Commune à affecter.
    session : SessionFixe
        Session candidate.
    derived : DerivedParameters
        Trajets, admissibilités et compatibilités du modèle CP-SAT.
    config : OptimizerConfig
        Poids de l'objectif.

    Returns
    -------
    int | None
        ``w_t * tau`` (+ ``w_m`` pour une TPC en session PC), ou ``None`` si le
        trajet est inadmissible, la paire incompatible ou si C-08 l'interdit.
    """

    pivot_id = session.pivot_id
    key = (commune_id, pivot_id)
    if derived.a_ij.get(key, 0) != 1 or derived.b_ij.get(key, 1) != 1:
        return None
    if session.type_session == "TPC" and commune_id in derived.P:
        return None
    weights = config.parameters.objective_weights
    cost = weights.w_t * derived.tau_ij[key]
    if session.type_session == "PC" and commune_id in derived.T:
        cost += weights.w_m
    return cost


def resoudre_flot(
    derived: DerivedParameters,
    config: OptimizerConfig,
    sessions: list[SessionFixe],
    communes: list[str] | None = None,
    charges_fixees: dict[str, int] | None = None,
) -> ResultatFlot:
    """Affecte les CC des ``communes`` aux ``sessions`` à coût minimal.

    Parameters
    ----------
    derived : DerivedParameters
        Paramètres du modèle (``q_i``, trajets, admissibilités).
    config : OptimizerConfig
        ``L``, ``Q`` et poids de l'objectif.
    sessions : list[SessionFixe]
        Sessions ouvertes.
    communes : list[str] | None
        Communes à affecter ; toutes celles du modèle par défaut.
    charges_fixees : dict[str, int] | None
        CC déjà placées dans certaines sessions (communes fixées par la
        réparation) : elles réduisent la place libre et la demande ``L``.

    Returns
    -------
    ResultatFlot
        Flux par commune et session, CC non affectées, déficits et coût.

    Raises
    ------
    ErreurFlot
        Si OR-Tools ne trouve pas de flot optimal.
    """

    communes = list(derived.C if communes is None else communes)
    charges_fixees = charges_fixees or {}
    L, Q = config.parameters.L, config.parameters.Q

    n_c, n_s = len(communes), len(sessions)
    noeud_non_affecte = n_c + n_s
    noeud_secours = noeud_non_affecte + 1
    puits = noeud_secours + 1

    flow = min_cost_flow.SimpleMinCostFlow()
    total_cc = sum(derived.q_i[c] for c in communes)
    arcs_commune: dict[int, tuple[str, str]] = {}

    demandes = []
    for s_index, session in enumerate(sessions):
        charge = charges_fixees.get(session.id_session, 0)
        demande = max(0, L - charge)
        capacite = max(0, Q - charge)
        demandes.append(demande)
        noeud = n_c + s_index
        flow.add_arc_with_capacity_and_unit_cost(noeud, puits, max(0, capacite - demande), 0)
        flow.add_arc_with_capacity_and_unit_cost(noeud_secours, noeud, demande, PENALITE_DEFICIT)
        flow.set_node_supply(noeud, -demande)

    for c_index, commune_id in enumerate(communes):
        q = derived.q_i[commune_id]
        flow.set_node_supply(c_index, q)
        for s_index, session in enumerate(sessions):
            cost = cout_arc(commune_id, session, derived, config)
            if cost is not None:
                arc = flow.add_arc_with_capacity_and_unit_cost(c_index, n_c + s_index, q, cost)
                arcs_commune[arc] = (commune_id, session.id_session)
        arc = flow.add_arc_with_capacity_and_unit_cost(c_index, noeud_non_affecte, q, PENALITE_NON_AFFECTE)
        arcs_commune[arc] = (commune_id, "")

    somme_demandes = sum(demandes)
    flow.add_arc_with_capacity_and_unit_cost(noeud_non_affecte, puits, total_cc, 0)
    flow.add_arc_with_capacity_and_unit_cost(noeud_secours, puits, somme_demandes, 0)
    flow.set_node_supply(noeud_non_affecte, 0)
    flow.set_node_supply(noeud_secours, somme_demandes)
    flow.set_node_supply(puits, -total_cc)

    status = flow.solve()
    if status != flow.OPTIMAL:
        raise ErreurFlot(f"Flot non résolu (statut OR-Tools {status}).")

    resultat = ResultatFlot(cout_total=int(flow.optimal_cost()))
    for arc, (commune_id, session_id) in arcs_commune.items():
        units = int(flow.flow(arc))
        if units == 0:
            continue
        if session_id:
            resultat.flux.setdefault(commune_id, {})[session_id] = units
        else:
            resultat.non_affectees[commune_id] = units
    for s_index, session in enumerate(sessions):
        recu = sum(par_session.get(session.id_session, 0) for par_session in resultat.flux.values())
        manque = demandes[s_index] - recu
        if manque > 0:
            resultat.deficits[session.id_session] = manque
    return resultat
