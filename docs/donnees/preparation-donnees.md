# Préparation des données

Commande `prepare-data` ([commandes-optimiseur](../../docs/outils/commandes-optimiseur.md)), code `code/optimiseur/src/cc_formation_optimizer/data_preparation.py`. Elle lit les ODS bruts de `donnees/brutes/` (section `data_preparation` de `code/optimiseur/config/config_ear2027.yaml`) et écrit les CSV propres décrits dans donnees-entree.

| Source brute | Feuille | Devient |
|---|---|---|
| `info_minimum.ods` | Feuille1 | `communes_clean.csv` (colonnes « Code commune », « Commune », « Catégorie », « Territoire EAR 2027 », « Population 2023 », « Logements 2023 ») |
| `matrice_temps_trajets_max_90min.ods` | matrix_minutes (matrice large, lignes = origines) | `temps_trajet_clean.csv` (format long) |
| `cities_geocoded.ods` | cities (`insee_code`, `lat`, `lon`) | coordonnées jointes aux communes (fichier retrouvé, Q08 ✅, inventaire-donnees) |

Contrôles : codes INSEE normalisés, catégories PC/TPC, doublons, valeurs manquantes. `--report` écrit `outputs/reports/rapport_preparation_donnees.md` ; `--dry-run` n'écrit rien ; `--strict` échoue en cas d'anomalie bloquante.

Résultat vérifié le 03/12/2026 sur les données du dépôt : 543 communes (342 PC, 201 TPC), 47 698 trajets, 0 anomalie bloquante, 4 non bloquantes (latitude et longitude absentes faute de `cities_geocoded.ods`).

La préparation ajoute **par défaut** les trajets diagonaux i → i à 0 min, absents de la matrice brute (D-029) : sans eux, aucun pivot ne peut être dans sa propre session. Bilan dans `outputs/reports/rapport_diagonale_temps_trajet.json` (vérifié le 03/12/2026 : 543 ajoutées). `--sans-diagonales` reproduit l'ancien comportement. On peut aussi fournir directement les CSV propres sans passer par cette commande.
