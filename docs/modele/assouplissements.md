# Assouplissements hiérarchiques

Commande `solve-relaxed` ([commandes-optimiseur](../../docs/outils/commandes-optimiseur.md)), code `code/optimiseur/src/cc_formation_optimizer/relaxation.py`. Si la configuration initiale ne donne pas de solution validée, l'outil essaie des copies de la configuration, niveau par niveau, et s'arrête à la **première solution validée**. Le champ `level` des rapports porte le même numéro que l'identifiant (niveau 1 = A-1, … niveau 8 = A-8). À chaque tentative, toute la chaîne est relancée (paramètres, modèle, solveur, extraction, [validation](../../docs/modele/validation.md)).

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

La contrainte [C-08](../../docs/modele/contraintes.md) n'est **jamais** relâchée (D-007) : si elle bloque, c'est une décision métier. Les lieux imposés ([C-10](../../docs/modele/contraintes.md)) ne le sont pas non plus.

Sorties : `reports/journal_assouplissements.json`, `reports/rapport_assouplissements.md`, `reports/config_finale.yaml` ([exports-et-carte](../../docs/outils/exports-et-carte.md)).
