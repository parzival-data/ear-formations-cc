# Utilisation

## 1. Pour l'équipe métier : la page web

Adresse : la page GitHub Pages de ce dépôt (onglet **About** du dépôt, lien en haut à droite).

1. Choisir l'**année de l'EAR** (ou **Essai** pour tester : la demande est marquée comme essai, rien n'entre dans l'historique), puis déposer le **fichier des communes** (.ods, .xlsx ou .csv). Colonnes obligatoires : `Code commune`, `Catégorie` (PC ou TPC), `Territoire EAR`. Colonne facultative : `Population` (sinon prise sur geo.api.gouv.fr). Le fichier est lu dans le navigateur ; rien n'est envoyé avant l'étape 6.
2. En cas d'erreur, la page liste les lignes à corriger (code inconnu, catégorie non reconnue, doublon…). Corriger dans le tableur, puis redéposer.
3. La page **propose aussitôt une répartition** (quelques secondes) : elle choisit les lieux de formation et y rattache chaque commune au plus court trajet. Bilan, carte et tableau des lieux s'affichent. Les communes nouvelles, absentes du cache, ont un temps de trajet **estimé à vol d'oiseau** (signalé). Sur la carte, un trait relie chaque commune à son lieu de formation ; les traits marron épais sont les massifs qui coupent le passage, interrompus là où une route principale passe ; si un lien en franchit un, zoomer pour chercher la route.
4. **Télécharger** le **tableau Excel** (feuilles « Lieux de formation » et « Communes ») et la **carte** (image PNG).
5. Facultatif, dans les volets repliés : **imposer un lieu de formation** (une commune du fichier ; une session y aura lieu dans la proposition et dans le calcul définitif ; en dessous de 500 habitants, session TPC seulement), retirer ou ajouter un lieu de formation (les communes sont réparties à nouveau aussitôt), ou changer les **règles** (trajet maximal, taille des sessions, nombre de sessions PC et TPC), ce qui relance la proposition.
6. **Lancer le calcul définitif** : écrire une remarque si besoin, saisir le mot de passe reçu, cliquer sur « Lancer le calcul ». Le résultat (Excel, carte, rapport) arrive plus bas sur la page, en 20 minutes environ si les trajets sont connus, jusqu'à 2 heures pour une liste nouvelle. On peut fermer la page et revenir avec le même navigateur.

La répartition de la page est **provisoire** : c'est une heuristique rapide. Le calcul définitif (modèle exact) la refait entièrement.

Le classeur du calcul définitif (`repartition_earAAAA.xlsx`) a trois feuilles : « Résumé » (chiffres, règles, mode d'emploi), « Sessions » (une ligne par session, avec les points à vérifier) et « Communes » (une ligne par commune ; filtrer sur le numéro de session donne la liste à convoquer).

## 2. Pour le référent technique : le calcul définitif

Le calcul se lance normalement depuis la page. Pour le faire sur son ordinateur :

```bash
# une fois : installation (voir docs/outils/installation.md)
python -m pip install -e "code/campagne[local]" -e code/optimiseur -e code/temps-trajet

# avec le fichier des communes reçu :
ear controler communes_ear2028.csv --annee 2028          # contrôle seul
ear campagne 2028 communes_ear2028.csv \
    --trajet-max 60 --max-cc 14 --min-cc 6 --sessions-pc 50 --sessions-tpc 5
```

`ear campagne` contrôle le fichier, complète les temps de trajet manquants auprès de l'IGN (cache `campagnes/trajets/cache_trajets.csv`), prépare les données, lance le CP-SAT (20 min par défaut, `--temps` pour changer) avec assouplissement si nécessaire, puis range tout dans `campagnes/earAAAA/` :

```
campagnes/ear2028/
  entree/      fichier reçu, parametres.yaml
  calcul/      communes enrichies, trajets utilisés, config_utilisee.yaml, journal du solveur
  resultats/   repartition_ear2028.xlsx, carte_ear2028.html, rapport_ear2028.md
  journal.md
```

Une relance de la même année crée `essai-02/`, sans rien écraser. Pour un essai : `ear campagne essai FICHIER` range tout dans `campagnes/essais/AAAAMMJJ-HHMMSS/`, ignoré par Git, hors historique. Options utiles : `--lieu 38185` ou `--lieu 38185:TPC` (imposer un lieu, option répétable), `--hors-ligne` (cache seul, aucun appel réseau), `--sans-optimisation` (tout préparer sans lancer le solveur).

Pour repartir de sessions choisies à la main et seulement réaffecter les communes : commande `reassign` de l'optimiseur (`docs/outils/methodes-de-resolution.md`).

### Précalculer les trajets d'une région

Pour que la page ait de vrais temps IGN (et non des estimations) sur toute une région :

```bash
ear trajets-region --compter                 # complète les communes et compte (aucun appel IGN)
ear trajets-region --max-paires 140000       # une séance (environ 8 h à 5 requêtes/s) ; relancer pour reprendre
ear trajets-region --departements 14,27,50,61,76   # autre région
ear trajets-region --recalculer 38185,69123         # route modifiée : refaire les trajets de ces communes
ear trajets-region --avant 2027-01-01 --max-paires 140000   # rafraîchir les trajets calculés avant une date
```

Pour une même paire, le calcul le plus récent l'emporte, quel que soit le fichier. Les trajets de plus de 5 ans sont recalculés d'office.

Résultats dans `campagnes/trajets/region/cache_DD.csv` (un fichier par département), réutilisés par `ear campagne` et par la page après `python3 outils/web/construire_donnees.py`.

Le précalcul d'Auvergne-Rhône-Alpes est terminé (22 décembre 2026, 1 082 299 trajets). Le workflow « Trajets AURA » (`.github/workflows/trajets.yml`) permet d'en refaire une partie sur GitHub : il se lance à la main, en donnant les départements d'origine.

## 3. Mettre à jour les données de la page

```bash
python3 outils/web/construire_donnees.py   # web/donnees/ (communes, règles, trajets/DD.json) depuis le cache et le référentiel
python3 outils/web/construire_massifs.py   # massifs de la carte : seulement pour une nouvelle région (réseau ; numpy scipy scikit-image shapely)
node --test web/tests/moteur.test.js        # tests du moteur de la page
```
