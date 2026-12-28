# Architecture

```
fichier des communes ──► contrôle + enrichissement ──► temps de trajet ──► optimisation ──► résultats
 (équipe métier)         code/campagne (ear)           code/temps-trajet    code/optimiseur    campagnes/earAAAA/
        │                       ▲
        └── page web (web/) ────┘  même contrôle en JavaScript, réaffectation rapide à sessions fixées
```

## Paquets Python

| Paquet | Rôle | Point d'entrée |
|---|---|---|
| `code/campagne` (`ear_campagne`) | Lecture du fichier (csv/ods/xlsx), contrôles ligne par ligne, référentiel des communes (geo.api.gouv.fr, coordonnées de la mairie sinon du centre), orchestration d'une campagne annuelle | `ear controler`, `ear campagne` |
| `code/temps-trajet` (`travel_times`) | Temps de trajet voiture IGN Géoplateforme, appels parallèles sous limite de débit, cache CSV commun à toutes les années | `travel-times` |
| `code/optimiseur` (`cc_formation_optimizer`) | Modèle CP-SAT (OR-Tools), assouplissement hiérarchique, validation indépendante, exports (classeur, carte), réaffectation par flot de coût minimal | `cc-formation-optimizer` |

Le cœur de `ear_campagne` (`communes.py`, `referentiel.py`) n'utilise que la bibliothèque standard.

## Page web (`web/`)

Statique, sans serveur : GitHub Pages la publie depuis `web/` (`.github/workflows/pages.yml`).

- `moteur.js` : contrôle du fichier (mêmes règles et messages que `ear_campagne`), modèle (CC par commune, coûts d'éligibilité, temps admissibles), **flot de coût minimal** (plus courts chemins successifs) et réaffectation à sessions fixées, réparation des communes à 2 CC comprise ; `proposerSessions` choisit les lieux de formation pour une liste nouvelle (couverture gloutonne, recentrage sur le meilleur lieu, fermeture des sessions de trop, puis recherche locale : ouvrir, fermer, déplacer, échanger une session ou changer son type, chaque mouvement noté par un gain estimé puis vérifié par le flot ; une dizaine de secondes au plus) ; `controlerSolution` revérifie chaque règle sur la répartition affichée et donne l'indicateur de qualité. La réaffectation reproduit la commande `reassign` de l'optimiseur : même objectif au point près sur la campagne 2027 (2 368 540).
- `app.js` : interface (dépôt du fichier, répartition proposée, carte Leaflet, export Excel avec SheetJS, carte en image PNG dessinée dans la page, lancement et suivi du calcul définitif).
- `calcul.js` : fil de calcul (Web Worker) qui lance `proposerSessions` sans figer la page ; repli sur le calcul dans la page si le navigateur refuse.
- `vendor/inter/` : police Inter (licence OFL), embarquée pour ne charger aucune police depuis un service tiers.
- `images/` : icône et illustration d'ouverture (`outils/web/dessiner_region.py`), selon la [charte graphique](charte-graphique.md).
- `donnees/` : référentiel des communes, temps de trajet IGN par département d'origine (`trajets/DD.json`, chargés selon le fichier déposé ; `trajets/index.json` donne les dates de calcul affichées par la page ; une paire au-delà de 120 min est gardée à 121), règles du modèle et estimation des trajets inconnus (droite minutes = a + b × km calée sur le cache) ; produit par `outils/web/construire_donnees.py`.
- `donnees/massifs.json` : trois ou quatre points par grand massif, écrits à la main, reliés sur la carte par un trait marron épais ; repère visuel, sans effet sur le calcul.
- `vendor/` : SheetJS et Leaflet copiés localement (aucun CDN).

## Calcul définitif

La page dépose le fichier contrôlé et la demande (année, règles, lieux imposés, remarque) dans un dépôt privé, par l'API GitHub, avec un accès chiffré que le mot de passe ouvre ; une action GitHub lance `ear campagne` (CP-SAT, environ 20 minutes) et la page affiche le résultat. Détails : `code/calcul-en-ligne/README.md`.

## Modèle

Voir [modele/probleme.md](modele/probleme.md) et les notes voisines : ensembles et paramètres, variables et objectif, contraintes, assouplissements, validation, limites.
