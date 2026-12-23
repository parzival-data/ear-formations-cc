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

Ce que le classeur ajoute aux CSV :

- **Version** : date et heure du calcul (heure de Paris), pour distinguer deux classeurs.
- **« Règle non respectée »** : session PC dans une commune sous le seuil interdit (500 habitants). C'est une pénalité du modèle, pas une contrainte ; le seuil est lu dans `calcul/config_utilisee.yaml`, donc les règles demandées et non les règles assouplies.
- **« Salle à réserver en premier : n communes sans autre lieu »** : communes de la session qui n'ont aucun autre lieu ouvert et permis dans la limite T, d'après `calcul/trajets_utilises.csv`. Les places libres ailleurs ne sont pas regardées.
- **Score** : le classeur dit qu'il mêle trajets, taille des lieux et mixité ; l'écart affiché n'est pas un écart de trajet.

Deux trajets moyens dans `statistiques_solution.json` : `temps_moyen_global` compte chaque commune une fois (sens inchangé) ; `temps_moyen_par_CC` compte chaque coordonnateur. Le classeur et la carte n'affichent que le second. De même `temps_trajet_moyen` et `temps_trajet_moyen_par_CC` dans `sessions.csv`.

Source de vérité d'un résultat : exports validés + `config_utilisee.yaml`.

## Alertes (non bloquantes)

Seuils dans `exports.alerts` de la configuration : `capacity_close_ratio` 0,9 (session proche de la capacité Q), `low_fill_ratio` 0,35 (session peu remplie), `travel_close_ratio` 0,9 (trajet proche de T), `high_tpc_mix_ratio` 0,4 (forte mixité TPC dans une session PC), `high_eligibility_cost` 500, `population_dispersion_ratio` 5. S'y ajoutent : session multi-territoires, commune rattachée à un pivot d'un autre territoire. Calcul exact : `code/optimiseur/src/cc_formation_optimizer/export.py`.

## Carte

Page HTML autonome, dans le style de la carte de la page web (D-046) : petit point = commune, gros point cerclé = lieu de formation (disque central d'une autre couleur s'il accueille deux sessions), couleur = session (jamais proche du marron des massifs), traits vers le lieu affichés d'office, 13 grands massifs en trait marron épais.

- **Seule alerte visuelle** : le trajet long (`travel_close_ratio`, 90 % de T ou plus), en trait épais et dans la colonne « À vérifier ». Les autres motifs des CSV restent dans l'infobulle et le détail, traduits (« À noter »).
- Les numéros de session sont ceux de la feuille « Sessions » du classeur.
- Filtres : territoire, type, catégorie, trajets longs, lieux seuls, session sélectionnée (clic sur une commune ou sur une ligne du tableau).
- Les textes du fichier déposé sont échappés avant affichage.
- Les massifs sont recopiés de `web/donnees/massifs.json` dans `code/optimiseur/src/cc_formation_optimizer/map_export.py`, car la carte doit tenir en un fichier ; un test vérifie l'égalité.

Nécessite les coordonnées des communes (`cities_geocoded.ods`, voir inventaire-donnees). Le fond de carte (© IGN) est chargé en ligne à l'ouverture.

La page web publique dessine sa propre carte (Leaflet) à partir des mêmes principes (campagnes-annuelles, section 9).
