# Ensembles et paramètres

Calculés par `code/optimiseur/src/cc_formation_optimizer/parameters.py` à partir des données propres et de `code/optimiseur/config/config_ear2027.yaml`. Les invariants de configuration sont vérifiés par `code/optimiseur/src/cc_formation_optimizer/config.py` (schéma documentaire : `code/optimiseur/config/schema.yaml`).

## Ensembles

| Notation | Sens |
|---|---|
| $C$ | communes à affecter (543) |
| $P \subset C$, $T \subset C$ | communes PC et TPC, avec $C = P \cup T$, $P \cap T = \varnothing$ |
| $F = C$ | pivots candidats : toute commune peut accueillir une session |
| $S = \{(j,m) : j \in F, m \le M_j\}$ | sessions candidates (« slots ») : $M_j = 3$ si $j \in P$, $1$ si $j \in T$ |

Attention : $T$ désigne aussi le seuil de temps. Le contexte lève l'ambiguïté. Un slot n'est qu'une possibilité : il devient une session si sa variable d'ouverture vaut 1 ([variables-et-objectif](../../docs/modele/variables-et-objectif.md)).

## Paramètres dérivés des données

- **Nombre de CC** : $q_i = 1$ si la population $p_i \le 5000$, sinon $q_i = 2$ (D-005).
- **Temps de trajet** $\tau_{ij} \ge 0$, orienté (i → j et j → i sont distincts).
- **Admissibilité** : $a_{ij} = 1$ si le trajet existe et $\tau_{ij} \le T$, sinon 0 (D-008).
- **Compatibilité métier** : $b_{ij} \in \{0,1\}$, 1 par défaut ; un fichier optionnel peut interdire des couples (donnees-entree).

## Paramètres de configuration (valeurs actuelles, D-006)

| Paramètre | Valeur | Rôle |
|---|---:|---|
| T | 60 | temps maximal commune → pivot (minutes) |
| Q | 14 | capacité maximale d'une session (en CC) |
| L | 6 | remplissage minimal d'une session ouverte (en CC) |
| f | 50 | budget maximal de sessions PC |
| k | 5 | budget maximal de sessions TPC |
| B | 55 | budget total, invariant $B = f + k$ |
| M_PC / M_TPC | 3 / 1 | slots par pivot PC / TPC |
| seuil population | 5000 | au-delà, 2 CC |
| w_t, w_e, w_m | 100, 1000, 20 | poids de l'objectif ([variables-et-objectif](../../docs/modele/variables-et-objectif.md)) |
| time_limit_seconds | 1200 | limite du solveur ([solveur-cp-sat](../../docs/modele/solveur-cp-sat.md)) |
| num_workers, random_seed | 8, 1 | parallélisme, reproductibilité |

Effets : un T plus bas réduit le modèle mais risque l'infaisabilité ; un T plus haut l'inverse. Taille du modèle : $|X| = \sum_i \sum_j M_j \, \mathbb{1}[a_{ij}=1] \, \mathbb{1}[b_{ij}=1]$.

## Coûts d'éligibilité des pivots (D-009)

| Population du pivot | e_PC | e_TPC | Lecture |
|---|---:|---:|---|
| 1501 et plus | 0 | 0 | pivot pleinement favorable |
| 1000 à 1500 | 100 | 50 | légèrement pénalisé |
| 500 à 999 | 500 | 150 | nettement moins souhaitable |
| 0 à 499 | 1 000 000 000 | 500 | pivot PC quasi exclu (pénalité, pas interdiction) |

Ce sont des pénalités multipliées par w_e. Le niveau d'assouplissement [A-8](../../docs/modele/assouplissements.md) peut remplacer la valeur « infinie » par 100 000.
