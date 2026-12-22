# Contraintes du modèle

Contraintes **dures** : une solution qui en viole une n'est pas faisable. Toutes sont construites dans `code/optimiseur/src/cc_formation_optimizer/model_builder.py` et recontrôlées après résolution par `code/optimiseur/src/cc_formation_optimizer/validation.py` ([validation](../../docs/modele/validation.md)). Notations : [ensembles-et-parametres](../../docs/modele/ensembles-et-parametres.md), [variables-et-objectif](../../docs/modele/variables-et-objectif.md).

| ID | Contrainte | Formule | Remarque |
|---|---|---|---|
| C-01 | Affectation unique | $\sum_{(j,m)} x_{ijm} = 1 \;\; \forall i$ | Aucune commune oubliée ni affectée deux fois. |
| C-02 | Pas d'affectation sans ouverture | $x_{ijm} \le y_{jm}$ | |
| C-03 | Capacité et remplissage | $L\,y_{jm} \le \sum_i q_i x_{ijm} \le Q\,y_{jm}$ | En nombre de CC. Assouplie par [A-5](../../docs/modele/assouplissements.md) et [A-6](../../docs/modele/assouplissements.md). |
| C-04 | Cohérence type / ouverture | $z_{jm} \le y_{jm}$ | Une session fermée n'a pas de type. |
| C-05 | Budget PC | $\sum (y_{jm} - z_{jm}) \le f$ | Assouplie par [A-7](../../docs/modele/assouplissements.md). |
| C-06 | Budget TPC | $\sum z_{jm} \le k$ | B = f + k est un invariant de configuration. |
| C-07 | Ordre d'ouverture des slots | $y_{j,m+1} \le y_{jm} \;\; \forall j \in P$ | Casse les symétries entre slots d'un même pivot PC. |
| C-08 | Pas de commune PC en session TPC | $x_{ijm} \le 1 - z_{jm} \;\; \forall i \in P$ | D-007. Jamais relâchée automatiquement. Porte sur les communes affectées, pas sur le pivot (Q02). |
| C-09 | Définition de la mixité | $d_{jm} \ge \sum_{i \in T} q_i x_{ijm} - Q\,z_{jm}$, $d_{jm} \ge 0$ | Compte les CC TPC dans une session PC ; nul pour une session TPC. |
| C-10 | Lieux imposés (facultative) | $\sum_m y_{jm} \ge 1 \;\; \forall j$ imposé | D-044. Écrite seulement si `parameters.lieux_imposes` n'est pas vide ; sinon le modèle est inchangé. Avec un type demandé : $\sum_m z_{jm} \ge 1$ (TPC) ou $\sum_m (y_{jm} - z_{jm}) \ge 1$ (PC). Un lieu à coût PC infini (moins de 500 habitants) est toujours imposé en TPC. Jamais relâchée. |

L'admissibilité des trajets ($a_{ij}$, seuil T) et la compatibilité ($b_{ij}$) ne sont pas des contraintes écrites : elles décident quelles variables $x_{ijm}$ existent (D-008).

**Construction** (`code/optimiseur/src/cc_formation_optimizer/model_builder.py`) : les variables $x_{ijm}$ sont indexées par commune et par slot avant d'écrire C-01, C-03 et C-09, au lieu de relire toutes les variables pour chaque commune ou chaque slot. Sur les données réelles (543 communes, 57 264 variables $x$), la construction passe de 134 à 150 s à moins de 2 s, pour un modèle **identique** (même empreinte du modèle CP-SAT, vérifiée le 21/12/2026). Gain surtout pour `menu`, qui construit le modèle une fois par profil.

Ce que ces contraintes **n'imposent pas** : [limites-du-modele](../../docs/modele/limites-du-modele.md).
