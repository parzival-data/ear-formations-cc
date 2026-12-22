# Exports et carte

Produits **uniquement après** une [validation](../../docs/modele/validation.md) réussie. Code : `code/optimiseur/src/cc_formation_optimizer/export.py` et `code/optimiseur/src/cc_formation_optimizer/map_export.py`.

| Fichier (sous `outputs/`) | Contenu |
|---|---|
| `solutions/sessions.csv` | une ligne par session : pivot, type, rang, territoire majoritaire, communes et CC, remplissage, temps, volumes PC/TPC, coûts, alertes |
| `solutions/communes_affectees.csv` | une ligne par commune : session, pivot, type, temps, `is_pivot`, `is_same_territory_as_pivot`, alertes |
| `solutions/solution_formations.xlsx` | les mêmes tableaux + statistiques, validation, configuration (si openpyxl) |
| `reports/rapport_solution.md` | rapport lisible : statuts, volumes, objectif, contrôles, alertes, top 10 |
| `reports/statistiques_solution.json` | indicateurs pour la machine |
| `reports/config_utilisee.yaml` | copie exacte de la configuration : **source de reproductibilité** |
| `maps/solution_map.html` | carte autonome (avec `--map`) |

`ear campagne` ne remet pas `solution_formations.xlsx` à l'équipe métier : il écrit un **classeur lisible** `resultats/repartition_earAAAA.xlsx` (D-044, `code/campagne/src/ear_campagne/classeur.py`) à partir des deux CSV, avec trois feuilles (« Résumé », « Sessions », « Communes ») et une colonne « À vérifier » en clair.

Source de vérité d'un résultat : exports validés + `config_utilisee.yaml`.

## Alertes (non bloquantes)

Seuils dans `exports.alerts` de la configuration : `capacity_close_ratio` 0,9 (session proche de la capacité Q), `low_fill_ratio` 0,35 (session peu remplie), `travel_close_ratio` 0,9 (trajet proche de T), `high_tpc_mix_ratio` 0,4 (forte mixité TPC dans une session PC), `high_eligibility_cost` 500, `population_dispersion_ratio` 5. S'y ajoutent : session multi-territoires, commune rattachée à un pivot d'un autre territoire. Calcul exact : `code/optimiseur/src/cc_formation_optimizer/export.py`.

## Carte

Page HTML autonome : cercles = PC, carrés = TPC, gros symbole = pivot, couleur = session, contour = niveau d'alerte. Filtres (pivots seuls, alertes), tableaux des sessions et communes. Nécessite les coordonnées des communes (`cities_geocoded.ods`, voir inventaire-donnees). Le fond de carte est chargé en ligne à l'ouverture.

La page web publique dessine sa propre carte (Leaflet) à partir des mêmes principes (campagnes-annuelles, section 9).
