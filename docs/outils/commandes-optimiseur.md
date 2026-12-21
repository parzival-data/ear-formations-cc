# Commandes de l'optimiseur

Le plus simple est le lanceur commun `python lancer.py cp-sat` depuis la racine ([methodes-de-resolution](../../docs/outils/methodes-de-resolution.md)). Les commandes détaillées ci-dessous se lancent depuis `code/optimiseur/` ([installation](../../docs/outils/installation.md)), aussi sous la forme `python -m cc_formation_optimizer …`. Point d'entrée : `code/optimiseur/src/cc_formation_optimizer/cli.py`.

| Commande | Rôle |
|---|---|
| `guided-run --config config/config_ear2027.yaml` | Parcours guidé complet pour un non-expert (execution-guidee). |
| `validate-config --config …` | Vérifie les invariants de configuration (B = f + k, etc.). |
| `show-config --config …` | Résume T, Q, L, B, f, k, M_PC, M_TPC. |
| `prepare-data --config … --report` | ODS bruts → CSV propres ([preparation-donnees](../../docs/donnees/preparation-donnees.md)). Options `--dry-run`, `--strict`, `--input-dir`, `--output-dir`. Ajoute **par défaut** les trajets commune → elle-même à 0 min (D-029) ; `--sans-diagonales` les retire. |
| `diagnose --config …` | Volumes, borne minimale de sessions, trajets admissibles, alertes avant résolution (`diagnostics.py`). |
| `solve --config … --export --map --output-dir outputs` | Résout, valide, exporte ([solveur-cp-sat](../../docs/modele/solveur-cp-sat.md), [validation](../../docs/modele/validation.md), [exports-et-carte](../../docs/outils/exports-et-carte.md)). ⚠️ Sans `--export`, rien n'est écrit. |
| `solve-relaxed --config … --export --map` | Même chose avec [assouplissements](../../docs/modele/assouplissements.md). |
| `evaluate --solution nom=fichier.csv [--solution …] --output-dir outputs/evaluation` | Mesure n'importe quelle solution (CP-SAT, heuristique, manuelle) avec les règles du modèle et écrit un tableau comparatif ([methodes-de-resolution](../../docs/outils/methodes-de-resolution.md)). `--min-cc 5` juge avec un autre L (ex. règles de juin 2026). |
| `reassign --solution fichier.csv [--fermer ID] [--ouvrir PIVOT[:TYPE]] --output-dir outputs/reaffectation` | Garde les sessions d'une solution et réaffecte toutes les communes à l'optimum (flot de coût minimal) ; écrit `solutions/communes_affectees.csv` au format CP-SAT et `reports/reaffectation.md` ([methodes-de-resolution](../../docs/outils/methodes-de-resolution.md)). |
| `menu [--profil NOM] [--temps-par-etape 300] [--tolerance 0] --export --map --output-dir outputs/menu` | Menu de solutions contrastées (`reference`, `sobre`, `trajet`, `equite`), validées et exportées par profil ; `menu.md` compare les profils avec l'écart prouvé de chaque étape (menu-de-solutions). Long : Timo le lance. |
| `poids --menu outputs/menu/menu.csv [--evaluation evaluation_x.json] (--preferences prefs.csv \| --inverse NOM) --output-dir outputs/poids` | Poids compatibles avec des préférences (comparaisons par paires du SES ou optimisation inverse sur une solution retenue) ; écrit `poids.md` et `poids.json` (menu-de-solutions). Quelques secondes. |
| `render-map --config … --solution-dir outputs` | Régénère la carte sans relancer le solveur. |
| `postprocess-business-rules --config … --input-dir outputs --output-dir outputs/postprocess --min-travel-time-gain-min 5` | Propositions R1 à R3 ([surcouche-metier](../../docs/modele/surcouche-metier.md)). |

Exemple complet :

```bash
cd code/optimiseur
cc-formation-optimizer prepare-data --config config/config_ear2027.yaml --report
cc-formation-optimizer diagnose --config config/config_ear2027.yaml
cc-formation-optimizer solve --config config/config_ear2027.yaml --export --map --output-dir outputs
cc-formation-optimizer postprocess-business-rules --config config/config_ear2027.yaml --input-dir outputs --output-dir outputs/postprocess
```

Pièges : modifier le YAML ne change pas les exports existants (relancer `solve`) ; vérifier `outputs/reports/config_utilisee.yaml` pour savoir quelle configuration a produit des exports.
