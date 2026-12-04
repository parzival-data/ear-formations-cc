# Variables et objectif

Construits dans `code/optimiseur/src/cc_formation_optimizer/model_builder.py`. Notations : [ensembles-et-parametres](../../docs/modele/ensembles-et-parametres.md).

## Variables de décision

| Variable | Domaine | Sens |
|---|---|---|
| $x_{ijm}$ | {0,1} | la commune $i$ est affectée à la session $(j,m)$ |
| $y_{jm}$ | {0,1} | la session $(j,m)$ est ouverte |
| $z_{jm}$ | {0,1} | la session est de type TPC (1) ou PC (0) |
| $d_{jm}$ | entier ≥ 0 | mixité résiduelle : CC TPC placés dans une session PC |

$x_{ijm}$ n'est créée **que si** $a_{ij} = 1$ et $b_{ij} = 1$ (D-008) : un couple interdit n'est pas pénalisé, il n'existe pas.

## Objectif

$$\min \; w_t \, O_{trajet} + w_e \, O_{éligibilité} + w_m \, O_{mixité}$$

- $O_{trajet} = \sum_{i,j,m} q_i \, \tau_{ij} \, x_{ijm}$ : minutes × CC (une commune à 2 CC pèse double).
- $O_{éligibilité} = \sum_{j,m} e_j^{PC} y_{jm} + (e_j^{TPC} - e_j^{PC}) z_{jm}$ : coût du pivot selon le type de session, sans produit de variables.
- $O_{mixité} = \sum_{j,m} d_{jm}$.

Le modèle reste linéaire.

## Hiérarchie induite par les poids actuels (w_t = 100, w_e = 1000, w_m = 20, D-010)

1. Respecter toutes les [contraintes](../../docs/modele/contraintes.md).
2. Éviter les pivots peu éligibles (un pivot PC de 1 000 à 1 500 habitants coûte 100 × 1000 = 100 000, soit 1 000 minutes-CC).
3. Minimiser les temps de trajet.
4. Limiter la mixité TPC dans les sessions PC, sans qu'elle l'emporte sur les trajets.

Le calcul de référence du 09/07/2026 utilise bien w_t = 100, w_e = 1000, w_m = 20 (resultats-cp-sat-2026-07). Les poids 80 / 30 cités par la doc d'origine n° 10 ne correspondent à aucune sortie retrouvée.
