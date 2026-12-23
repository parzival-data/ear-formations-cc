# Assouplissements hiérarchiques

Commande `solve-relaxed` ([commandes-optimiseur](../../docs/outils/commandes-optimiseur.md)), code `code/optimiseur/src/cc_formation_optimizer/relaxation.py`. Si le solveur **prouve** que la configuration initiale est impossible (`INFEASIBLE`), l'outil essaie des copies de la configuration, niveau par niveau, et s'arrête à la **première solution validée**. Le champ `level` des rapports porte le même numéro que l'identifiant (niveau 1 = A-1, … niveau 8 = A-8). À chaque tentative, toute la chaîne est relancée (paramètres, modèle, solveur, extraction, [validation](../../docs/modele/validation.md)).

| ID | Niveau | Valeurs configurées |
|---|---|---|
| A-1 | Configuration initiale | |
| A-2 | Ajuster le poids de mixité w_m | 250, 100, 50 |
| A-3 | Réduire les coûts d'éligibilité TPC | facteurs 0,75, 0,5, 0,25 |
| A-4 | Augmenter le seuil de trajet T | ×1,10, ×1,20, ×1,30 |
| A-5 | Réduire le remplissage minimal L ([C-03](../../docs/modele/contraintes.md)) | −1, −2, −3 |
| A-6 | Augmenter la capacité Q ([C-03](../../docs/modele/contraintes.md)) | +1, +2, +5 |
| A-7 | Augmenter les budgets f, k, B ensemble ([C-05](../../docs/modele/contraintes.md), [C-06](../../docs/modele/contraintes.md)) | f +1/+2, k +1/+2, B +2/+4 |
| A-8 | Remplacer les coûts « infinis » par une pénalité finie | 10⁹ → 100 000, si autorisé |

## Quand passe-t-on au niveau suivant ?

- **Impossibilité prouvée** (`INFEASIBLE`) : niveau suivant. A-2, A-3 et A-8 sont alors **sautés** : ils ne changent que des coûts, donc un problème impossible le reste. Leur configuration est conservée, mais ils ne sont plus essayés.
- **Temps écoulé** (`UNKNOWN`) ou erreur : arrêt. Rien ne prouve que les règles demandées sont impossibles ; le message de la campagne le dit.
- **Durée totale** : `relaxation.total_time_limit_seconds` (5 400 s, soit 90 min) borne l'ensemble des tentatives, pour rester sous les 220 min du calcul en ligne avec les trajets IGN. La dernière tentative reçoit le temps restant ; une tentative qui n'a plus de temps est notée `NOT_RUN`. Avec `ear campagne --temps`, une durée plus longue que ce budget l'emporte.

Chaque niveau repart de la configuration initiale : les assouplissements ne se cumulent pas.

## Trajets nécessaires à A-4

La campagne fournit à l'optimiseur les trajets jusqu'au plus grand seuil essayé, `ceil(T × facteur)` (78 min pour T = 60), et non jusqu'à T ; sinon A-4 n'aurait aucun trajet à ajouter. L'optimiseur filtre lui-même par T : le modèle du niveau A-1 ne change pas. Aucun trajet de plus n'est demandé à l'IGN. Limite : si T est au plus 120 min et que le seuil assoupli dépasse 120, les trajets tirés de la page s'arrêtent à 120 min.

## Ce qui n'est jamais assoupli

La contrainte [C-08](../../docs/modele/contraintes.md) n'est **jamais** relâchée (D-007) : si elle bloque, c'est une décision métier. Les lieux imposés ([C-10](../../docs/modele/contraintes.md)) ne le sont pas non plus.

## Sorties

`reports/journal_assouplissements.json`, `reports/rapport_assouplissements.md`, `reports/config_finale.yaml` ([exports-et-carte](../../docs/outils/exports-et-carte.md)).
