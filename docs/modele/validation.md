# Validation de la solution

Après résolution, `code/optimiseur/src/cc_formation_optimizer/solution_extractor.py` transforme les valeurs CP-SAT en objets métier (sessions ouvertes, communes affectées), puis `code/optimiseur/src/cc_formation_optimizer/validation.py` **recalcule indépendamment** depuis cette solution :

- affectation unique ([C-01](../../docs/modele/contraintes.md)) et existence des sessions référencées ;
- capacités et remplissage ([C-03](../../docs/modele/contraintes.md)) ;
- budgets ([C-05](../../docs/modele/contraintes.md), [C-06](../../docs/modele/contraintes.md)) ;
- absence de commune PC en session TPC ([C-08](../../docs/modele/contraintes.md)) ;
- temps de trajet existants et ≤ T, compatibilités ;
- cohérence de la mixité ([C-09](../../docs/modele/contraintes.md)) et objectif recalculé.

**Règle d'or** : solution exploitable = statut solveur OPTIMAL ou FEASIBLE + solution extraite + validation OK. Aucun export n'est produit si la validation échoue ([exports-et-carte](../../docs/outils/exports-et-carte.md)).

La validation algorithmique ne remplace pas la revue métier des alertes ([surcouche-metier](../../docs/modele/surcouche-metier.md), [limites-du-modele](../../docs/modele/limites-du-modele.md)).
