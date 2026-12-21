# Méthodes de résolution

Toutes les méthodes essayées pendant le stage se lancent par **une seule commande**, depuis la racine du dépôt, après l'[installation](../../docs/outils/installation.md) :

```bash
python lancer.py                 # liste des méthodes
python lancer.py <méthode>       # lance la méthode, puis l'évalue
python lancer.py comparer        # compare toutes les solutions disponibles
```

Code : `lancer.py` (bibliothèque standard seulement : il appelle les deux paquets de `code/`).

## La méthode recommandée : `cp-sat`

Le modèle exact ([variables-et-objectif](../../docs/modele/variables-et-objectif.md), [contraintes](../../docs/modele/contraintes.md), [solveur-cp-sat](../../docs/modele/solveur-cp-sat.md)) est la seule méthode qui respecte **toutes** les contraintes et minimise un objectif explicite. C'est elle qui a produit la solution de référence du 09/07/2026 (resultats-cp-sat-2026-07).

```bash
python lancer.py cp-sat                      # configuration de référence (1 200 s, 8 cœurs)
python lancer.py cp-sat --temps 600 --coeurs 4
python lancer.py cp-sat-assoupli             # si le modèle strict est infaisable (A-1 à A-8)
python lancer.py mini-test                   # 2 communes, moins d'une seconde : vérifie l'installation (et le menu)
python lancer.py menu                        # 4 solutions contrastées à présenter au SES (D-038 🟡)
```

Le lanceur prépare d'abord les données **avec les diagonales** (commune → elle-même, 0 min), comportement par défaut de `prepare-data` (D-029) : sans elles, aucun pivot ne peut être dans sa propre session (resultats-cp-sat-2026-12). `--sans-diagonales` les retire.

Le calcul est long : Timo le lance à la main ; une IA ne lance que `mini-test`.

## Toutes les méthodes

| Méthode | Famille | Ce qu'elle fait | Durée |
|---|---|---|---|
| `cp-sat` ★ | Modèle exact | Modèle complet, objectif pondéré w_t, w_e, w_m | 20 min |
| `cp-sat-assoupli` | Modèle exact | Assouplissement hiérarchique ([assouplissements](../../docs/modele/assouplissements.md)) | jusqu'à plusieurs × 20 min |
| `menu` | Modèle exact | 4 solutions contrastées : référence, moins de sessions, trajet total minimal, pire trajet minimal (menu-de-solutions) | jusqu'à 7 × 5 min (`--temps` par étape) |
| `reaffectation` | Amélioration | Garde les sessions d'une solution et réaffecte toutes les communes à l'optimum (ci-dessous) | secondes |
| `glouton-repare` | Heuristique | `glouton`, puis réparation locale stricte (ci-dessous) | < 1 min |
| `glouton` | Heuristique | Pivots PC par k-medoids, complément TPC, quelques formations TPC (heuristiques-bac-a-sable) | secondes |
| `glouton-22juin` | Heuristique | Version du 22 juin (pivots de plus de 1 500 habitants) | secondes |
| `k-medoids` | Regroupement | k-medoids sur toutes les communes (k = 50), sans capacité | secondes |
| `k-medoids-pc` | Regroupement | k-medoids sur les PC, taille limitée | secondes |
| `pc-complement-tpc` | Regroupement | Groupes PC complétés par des TPC proches | secondes |
| `pc-tpc-equilibre` | Regroupement | Variante équilibrée avec groupes TPC | secondes |
| `kmeans-23juin` | Regroupement | k-means sur profils de temps (23 juin) | secondes |
| `manuel-juin` | Archive | Solution corrigée à la main le 18/06/2026, réévaluée | instantané |
| `reference-juillet` | Archive | Solution CP-SAT du 09/07/2026, réévaluée | instantané |

Options des heuristiques : `--capacite` (Q, 14), `--temps-max` (T, 60), `--min-cc` (L, 6 ; le stage utilisait 5).

`--min-cc` change aussi le L utilisé pour **juger** une solution. Sans lui, l'évaluation prend le L de la configuration (6), sauf `manuel-juin`, jugée avec L = 5 comme en juin 2026. `python lancer.py comparer --min-cc 5` compare tout avec les règles de juin.

Sorties : `sorties/<méthode>/` (ignoré par Git), avec le bilan dans `sorties/<méthode>/evaluation/`.

## Réaffectation optimale (`reaffectation`)

Garde les sessions (pivot et type) d'une solution existante et réaffecte **toutes** les communes à coût minimal, avec les règles du CP-SAT (trajet ≤ T, 6 à 14 CC, pas de PC en session TPC, mêmes poids). C'est l'étape d'affectation de conception-kmedoides-transport : un flot de coût minimal d'OR-Tools, puis la réparation des communes à 2 CC que le flot couperait. Code : `code/optimiseur/src/cc_formation_optimizer/heuristique_transport/reaffectation.py`, commande `reassign` ([commandes-optimiseur](../../docs/outils/commandes-optimiseur.md)).

```bash
python lancer.py reaffectation                              # sessions de sorties/cp-sat, sinon reference-juillet
python lancer.py reaffectation --depart glouton-repare      # sessions d'une autre méthode ou d'un CSV
python lancer.py reaffectation --fermer 01183_1 --ouvrir 69123:PC
```

Usage typique : le SES ferme, déplace ou ajoute une session à la main ; la réaffectation remet toutes les communes à l'optimum en quelques secondes, sans relancer 20 min de CP-SAT. `--ouvrir PIVOT[:TYPE]` ouvre une session (PC par défaut). Les budgets f et k, les emplacements par pivot et les pivots interdits ne sont pas imposés (les sessions sont un choix de l'utilisateur) : ils sont signalés en alerte et dans l'évaluation. Une session restée vide est retirée ; une session sous L est signalée.

Bilan : `sorties/reaffectation/reports/reaffectation.md` (communes déplacées, communes à 2 CC réparées, objectif). Sur les données réelles (04/12/2026) : à partir de `reference-juillet`, même objectif (2 368 440), ce qui confirme que l'affectation du CP-SAT était déjà optimale pour ses sessions ; en fermant une session, 54 sessions, toutes les communes affectées, objectif 2 388 740, en moins de 3 s.

## Réparation locale (`glouton-repare`)

Automatise la correction « manuelle stricte » de juin (resultats-heuristique-2026-06). Code : `code/temps-trajet/src/travel_times/sandbox_repair.py`, commande `travel-times bac-a-sable repair-cc`. Sans jamais dépasser T ni Q, et sans mettre une PC en session TPC ([C-08](../../docs/modele/contraintes.md)) :

1. **insertion** de chaque commune non affectée dans la formation atteignable la plus proche qui a de la place ;
2. **échange puis insertion** : un membre d'une formation pleine part vers une autre formation atteignable, ce qui libère la place ;
3. **nouveau créneau** si le budget de formations le permet, au pivot qui couvre le plus de communes restantes ;
4. **complément** des formations sous L par des communes proches prises à des formations qui restent au-dessus de L.

Le journal `*_actions.csv` trace chaque mouvement. Sur les données réelles (03/12/2026), les 10 échanges de l'étape 2 sont exactement ceux faits à la main en juin, et toutes les communes sont affectées.

## Évaluation commune

Chaque solution, quelle que soit sa méthode, est mesurée par `cc-formation-optimizer evaluate` (`code/optimiseur/src/cc_formation_optimizer/evaluation.py`) avec **les règles du modèle** : affectation unique (C-01), capacité et remplissage (C-03), budgets (C-05, C-06), pas de commune PC en session TPC (C-08), trajets connus et ≤ T (D-008), compatibilités `b_ij`, nombre de sessions par pivot (`M_PC`, `M_TPC`), un seul pivot et un seul type par session, objectif recalculé avec les poids de la configuration. Comme dans le modèle, un trajet absent de la matrice est une violation : le temps écrit dans le fichier ne sert qu'aux indicateurs. Le contrôle est fiable : il retrouve à l'unité l'objectif du solveur pour les calculs de juillet (2 368 440) et de décembre (3 148 180).

Bilan au 03/12/2026 (`python lancer.py comparer`, heuristiques avec L = 6) :

| Méthode | Réalisable | Communes affectées | Sessions | Temps moyen | Objectif |
|---|---|---:|---:|---:|---:|
| `reference-juillet` (CP-SAT) | oui | 543 | 55 | 22,6 min | **2 368 440** |
| `glouton-repare` | oui, mais 2 pivots PC de moins de 500 habitants | 543 | 52 | 26,8 min | 8 836 857 |
| `glouton` | non (12 communes sans session) | 531 | 49 | 26,6 min | — |
| `manuel-juin` (jugée avec L = 5) | non : 4 communes PC en session TPC (C-08) ; 1 pivot TPC avec deux sessions (M_TPC = 1, contrôle ajouté le 19/12/2026) ; aucune session sous L ; en plus, 2 pivots PC de moins de 500 habitants | 543 | 51 | 27,3 min | — |
| regroupements (`k-medoids`…) | non (capacité, budgets, C-08) | 342 à 543 | 40 à 50 | 21 à 33 min | — |

Lecture (03/12/2026, après l'audit) :

- **Ne pas lire l'objectif seul.** Il additionne les trajets (w_t × minutes × CC) et le coût des pivots (w_e × éligibilité). L'objectif de `glouton-repare` est presque 4 fois celui du CP-SAT, mais surtout à cause du coût des pivots : en temps moyen, l'écart est de 26,8 contre 22,6 min (environ +19 %).
- L'évaluation **met à part** les pivots PC de moins de 500 habitants (coût « infini » 10⁹, Q12) : dans le modèle, ces solutions seraient prohibitives.
- L'objectif n'est comparable qu'entre solutions réalisables : une commune non affectée ne coûte rien.
- Le tableau de `comparer` donne désormais aussi les trajets de plus de 45 min, les pivots dans leur propre session, le coût des pivots et le nombre de sessions sous L.

## Pour une IA

- Ne jamais lancer `cp-sat` ni `cp-sat-assoupli` sans l'accord de Timo : `mini-test` suffit pour vérifier.
- Les heuristiques et `comparer` sont légers (quelques secondes).
- Ajouter une méthode : une entrée dans `METHODES` et `LANCEURS` de `lancer.py`, qui renvoie le CSV « une ligne par commune » ; l'évaluation suit automatiquement.

## Méthode en conception

- k-médoïdes avec capacités et transport optimal, solution de départ du CP-SAT : conception-kmedoides-transport (D-032 🟡). Seule l'étape d'affectation est codée (`reaffectation`, D-033) ; le choix des médoïdes, la recherche locale et le hint ne le sont pas.
