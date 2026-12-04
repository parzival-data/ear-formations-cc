# Commandes des temps de trajet

Depuis `code/temps-trajet/` ([installation](../../docs/outils/installation.md)). Commande `travel-times` (alias `travel-time-core`), code `code/temps-trajet/src/travel_times/cli.py`. Principe : [temps-de-trajet](../../docs/donnees/temps-de-trajet.md).

| Commande | Rôle |
|---|---|
| `init` | crée les dossiers et la configuration par défaut |
| `validate-config` | vérifie la configuration |
| `import-communes` / `import-cities --input …` | importe les communes (CSV configuré / ODS) dans SQLite |
| `validate-input --input …` | contrôle codes INSEE, noms, doublons, catégories |
| `geocode --only-missing` | géocodage (réseau) |
| `build-candidates` | trajets candidats par proximité |
| `compute-batch --only-missing` / `compute` | temps routiers IGN (réseau, reprenable) |
| `route` | un trajet précis |
| `init-shared-cache` | initialise le CSV commun aux années depuis SQLite en lecture seule ; sans réseau, sans écrasement si le CSV existe |
| `compute-shared --dry-run` | reconstruit les candidats et compte les paires absentes/périmées ; peut initialiser le CSV, sans réseau |
| `compute-shared` | cache interannuel, puis IGN parallèle seulement pour les paires absentes/périmées ; `--communes-db …` choisit une base de communes déjà géocodées |
| `export`, `export-thresholds`, `export-matrices` | exports CSV/ODS depuis le cache SQLite ; sans `--thresholds`, seuils de `output.thresholds_minutes` (60, 75, 90, 120) |
| `export-from-matrix` | matrices filtrées (`matrice_temps_trajets_max_XXmin.ods`) dérivées de `donnees/brutes/matrice_temps_trajets_complete.ods`, sans SQLite ni réseau (~35 s) |
| `run-all --input …` / `run-pipeline` | tout enchaîner |
| `bac-a-sable …` | heuristiques de la phase 1 (heuristiques-bac-a-sable) |

Conseil : lancer les étapes une par une avant les appels IGN (volume d'appels important). Le mode par défaut est hors ligne ; activer le réseau dans `code/temps-trajet/config/config_travel_times.yaml` (`runtime.mode: ign`, `runtime.allow_network: true`).

Guides détaillés d'origine : `08-archives/docs-origine/temps-trajet/` (UTILISATION, COMMANDES, MAINTENANCE).

## Parcours interannuel (étape 1)

Depuis `code/temps-trajet/`, avec le package de cette copie installé (`python -m pip install -e .`) :

```powershell
$env:PYTHONPATH = "src"
python -m travel_times.cli --config config/config_travel_times.yaml init-shared-cache
python -m travel_times.cli --config config/config_travel_times.yaml compute-shared --dry-run
python -m travel_times.cli --config config/config_travel_times.yaml compute-shared
```

Sur les données EAR 2027, la dernière commande reste sans réseau : `candidates: 61140`, `cached: 61140`, `missing_or_expired: 0`, `computed: 0`, `failed: 0` (vérification datée du 03/12/2026). Par défaut les communes sont lues dans `shared_cache.seed_sqlite_path`, sans la modifier. Une autre campagne peut fournir `--communes-db chemin/base.sqlite` : même schéma `cities`, coordonnées déjà présentes. L'enrichissement annuel n'est pas encore construit.

Configuration dans `code/temps-trajet/config/config_travel_times.yaml` (chemins relatifs à `code/temps-trajet/`) :

```yaml
shared_cache:
  path: ../../campagnes/trajets/cache_trajets.csv
  seed_sqlite_path: ../../donnees/cache/travel_times.sqlite
  max_age_years: 5
ign:
  max_workers: 8
  rate_limit_per_sec: 5.0
  max_retries: 3
  backoff_initial_sec: 1.0
```

Une paire en cache valide n'est jamais forcée à recalculer : **pas d'option `--refresh`** pour ce parcours. Les paramètres `runtime.mode: ign` et `runtime.allow_network: true` sont nécessaires uniquement lorsqu'il manque des trajets. `runtime.max_couples` limite alors le nombre de paires absentes/périmées tentées, pas le nombre de succès déjà en cache. Les compteurs distinguent les paires candidates, réutilisées, à calculer, réussies et en échec ; une exécution avec échec retourne un code non nul.

Ne pas lancer d'appel réel IGN sans l'accord de Timo. Une clé éventuelle se fournit par variable d'environnement / secret GitHub **`IGN_API_KEY`** ; l'ancien nom `TRAVEL_TIMES_IGN_API_KEY` reste accepté en repli. Aucun jeton dans le YAML commité. Un seul calcul IGN à la fois par IP ; un deuxième écrivain sur le même cache est refusé. Les détails de reprise et de ralentissement sont dans campagnes-annuelles, section 6. Les commandes historiques restent distinctes et conservent leur fonctionnement SQLite.
