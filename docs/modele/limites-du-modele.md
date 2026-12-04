# Limites du modèle

Ce ne sont pas des bogues : elles délimitent ce que le modèle implémente. Chacune renvoie à une question à trancher.

**Le modèle autorise :**

- un pivot qui ne participe pas à sa propre session (Q01, règle [R2](../../docs/modele/surcouche-metier.md)) ;
- une session TPC portée par un pivot PC, si ce pivot n'est pas membre de la session (Q02, règle [R1](../../docs/modele/surcouche-metier.md)) ;
- des TPC dans des sessions PC, pénalisées par w_m (Q04) ;
- des sessions multi-territoires, seulement signalées (Q03) ;
- des coûts très élevés qui restent des pénalités (D-009) ;
- un statut FEASIBLE sans preuve d'optimalité ([solveur-cp-sat](../../docs/modele/solveur-cp-sat.md)).

**Le modèle interdit :** commune PC en session TPC ([C-08](../../docs/modele/contraintes.md)), trajet absent ou > T (D-008), dépassement des budgets et des capacités ([contraintes](../../docs/modele/contraintes.md)).

**Le modèle ignore :** superviseurs, calendriers, disponibilités (Q07) ; les coordonnées (elles ne servent qu'à la carte). Les trajets diagonaux i → i sont ajoutés par la préparation (D-029, [preparation-donnees](../../docs/donnees/preparation-donnees.md)).
