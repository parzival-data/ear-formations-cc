# Solveur CP-SAT

OR-Tools CP-SAT (D-004) : solveur de programmation par contraintes sur variables entières, qui combine propagation, apprentissage de clauses (Lazy Clause Generation), recherche parallèle et recherche locale (LNS). Appel : `code/optimiseur/src/cc_formation_optimizer/solver.py`.

## Paramètres ([ensembles-et-parametres](../../docs/modele/ensembles-et-parametres.md))

| Paramètre | Valeur | Pourquoi |
|---|---:|---|
| time_limit_seconds | 1200 | borne de 20 minutes : assez pour un modèle régional dense, reste auditable |
| num_workers | 8 | recherche parallèle diversifiée |
| random_seed | 1 | comparaisons plus reproductibles (pas bit à bit en parallèle) |
| log_search_progress | true | distinguer absence de solution, manque de temps et lenteur de preuve |

## Lire le statut

| Statut | Sens |
|---|---|
| OPTIMAL | solution faisable dont l'optimalité est prouvée |
| FEASIBLE | solution faisable, optimalité **non prouvée** |
| INFEASIBLE | aucune solution ne respecte les contraintes → [assouplissements](../../docs/modele/assouplissements.md) |
| MODEL_INVALID | modèle mal construit (bogue) |
| UNKNOWN | arrêt sans solution, souvent la limite de temps |

Seuls OPTIMAL et FEASIBLE mènent à l'extraction et à la [validation](../../docs/modele/validation.md). Trouver une solution faisable est souvent rapide ; prouver l'optimalité peut être beaucoup plus long.

## Borne, écart et versions

À chaque résolution, `code/optimiseur/src/cc_formation_optimizer/solver.py` relève la **borne inférieure prouvée** par CP-SAT (`BestObjectiveBound`) et l'**écart relatif** (objectif − borne) / max(1, |objectif|). Écart nul : solution prouvée optimale. Écart de 3 % en FEASIBLE : la solution est au plus 3 % au-dessus du meilleur objectif possible. Ces valeurs, le temps, les paramètres et les versions (Python, OR-Tools, paquet) sont écrits dans `statistiques_solution.json` (clé `solveur`) et dans la section « Solveur » de `rapport_solution.md` ([exports-et-carte](../../docs/outils/exports-et-carte.md)).
