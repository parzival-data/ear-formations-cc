# Calcul des temps de trajet

Package `travel_times` dans `code/temps-trajet/` (commandes : [commandes-temps-trajet](../../docs/outils/commandes-temps-trajet.md)). Indépendant de l'optimiseur : les deux échangent uniquement des fichiers (CSV/ODS).

## Principe (D-001, D-002)

1. Lire et valider le fichier des communes (ODS ou CSV) : `code/temps-trajet/src/travel_times/io_ods.py`, `code/temps-trajet/src/travel_times/data_loading.py`.
2. Géocoder par code INSEE avec `geo.api.gouv.fr`, en privilégiant la mairie : `code/temps-trajet/src/travel_times/geocode.py`.
3. Construire les trajets **candidats** par distance à vol d'oiseau (150 voisines par défaut, 120 pour une PC, 100 pour une TPC) : `code/temps-trajet/src/travel_times/candidates.py`, `code/temps-trajet/src/travel_times/distance.py`.
4. Calculer les temps routiers avec l'API **IGN Géoplateforme** (`data.geopf.fr/navigation/itineraire`, ressource `bdtopo-osrm`, voiture, plus rapide ; cadence configurable, 5 requêtes/s par défaut) : `code/temps-trajet/src/travel_times/ign_client.py`, `code/temps-trajet/src/travel_times/routing_client.py`.
5. Stocker succès et erreurs dans **SQLite** (`donnees/cache/travel_times.sqlite`, partagé par tout le dépôt), ce qui permet de reprendre après interruption : `code/temps-trajet/src/travel_times/db.py`.
6. Exporter : matrice complète et matrices filtrées à 60, 75, 90 et 120 min, plus un `temps_trajet_clean.csv` directement compatible avec l'optimiseur : `code/temps-trajet/src/travel_times/export.py`.

Configuration : `code/temps-trajet/config/config_travel_times.yaml`. Par défaut `runtime.mode: offline` et `runtime.allow_network: false` : aucun appel réseau sans le demander explicitement. Une clé IGN est facultative (`code/temps-trajet/.env.example`).

## Chiffres du calcul de juin 2026

61 140 trajets calculés, dont 60 776 « ok » et 364 en erreur ; 23 817 trajets ≤ 60 min, 47 088 ≤ 90 min, 56 467 ≤ 120 min (source : `08-archives/docs-origine/temps-trajet/note-etape-pour-ia.txt`). Les matrices résultantes sont dans `donnees/brutes/` (inventaire-donnees). La matrice ≤ 75 min, absente des sorties de juin, a été dérivée de la matrice complète le 03/12/2026 (37 399 cellules renseignées), sans recalcul : `code/temps-trajet/src/travel_times/export.py` (D-022). Le modèle utilise la matrice ≤ 90 min puis applique T = 60.

## Cache interannuel et appels parallèles

Le nouveau parcours `compute-shared` utilise `campagnes/trajets/cache_trajets.csv`, initialisé avec les **72 357 succès** effectivement présents dans la base retrouvée. Il conserve les dates de juin 2026 et les unités explicites (minutes, kilomètres), sans modifier la base historique. Les 61 140 candidats reconstruits pour les 543 communes sont couverts : deux passages du test d'intégration ne déclenchent aucun HTTP. Cela ne signifie pas que toutes les paires possibles ont été calculées.

Le contrat de validité, le journal CSV, les garanties de reprise, la cadence commune aux threads et les limites d'exploitation sont définis dans campagnes-annuelles, section 6 (D-028). Les erreurs restent réessayables, les trajets expirés ne sont pas utilisés comme repli et les estimations hors ligne ne sont pas injectées dans le cache IGN. Le pré-filtre isochrone n'est pas implémenté.

`ear campagne` lit dans l'ordre le cache commun et le précalcul régional (`campagnes/trajets/region/`), puis les trajets publiés avec la page (`web/donnees/trajets/`, minutes entières), qui tiennent lieu de précalcul dans la copie publique. Seules les paires absentes partout vont à l'IGN. Avant le 22/12/2026, le précalcul régional était compté comme connu mais pas lu : ses trajets manquaient au solveur.

Code : `code/temps-trajet/src/travel_times/shared_cache.py`, `code/temps-trajet/src/travel_times/rate_limit.py`, `code/temps-trajet/src/travel_times/pipeline.py`. Utilisation : [commandes-temps-trajet](../../docs/outils/commandes-temps-trajet.md). Le quota officiel de l'itinéraire reste à confirmer (Q15).
