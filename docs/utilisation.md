# Utilisation

## 1. Pour l'équipe métier : la page web

Adresse : la page GitHub Pages de ce dépôt (onglet **About** du dépôt, lien en haut à droite).

1. Choisir l'**année de l'EAR** (ou **Essai** pour tester : la demande est marquée comme essai, rien n'entre dans l'historique), puis déposer le **fichier des communes** (.ods, .xlsx ou .csv). Colonnes obligatoires : `Code commune`, `Catégorie` (PC ou TPC), `Territoire EAR`. Colonne facultative : `Population` (sinon prise sur geo.api.gouv.fr). Le fichier est lu dans le navigateur ; rien n'est envoyé à ce stade.
2. En cas d'erreur, la page liste les lignes à corriger (code inconnu, catégorie non reconnue, doublon…). Corriger dans le tableur, puis redéposer.
3. Ajuster si besoin les **règles** : trajet maximal, taille des sessions, nombre de sessions PC et TPC.
4. La page propose les **sessions** de la dernière répartition calculée et y affecte les communes au plus court trajet (en moins d'une seconde). On peut retirer une session ou en ajouter une dans une commune du fichier : l'affectation est recalculée aussitôt. Les communes nouvelles, absentes du cache, ont un temps de trajet **estimé à vol d'oiseau** (signalé).
5. **Envoyer** : télécharger le fichier contrôlé (`communes_earAAAA.csv`), cliquer **Ouvrir la demande** (compte GitHub gratuit nécessaire), glisser le fichier dans le champ prévu, puis **Create**. Le référent technique reçoit un e-mail.

La répartition de la page est **provisoire** : elle garde les sessions fixées. Le calcul définitif choisit aussi les lieux de formation (modèle exact).

## 2. Pour le référent technique : le calcul définitif

À la réception de l'e-mail (« Campagne EAR AAAA ») :

```bash
# une fois : installation (voir docs/outils/installation.md)
python -m pip install -e "code/campagne[local]" -e code/optimiseur -e code/temps-trajet

# télécharger le fichier joint au ticket, puis :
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

Une relance de la même année crée `essai-02/`, sans rien écraser. Pour un essai : `ear campagne essai FICHIER` range tout dans `campagnes/essais/AAAAMMJJ-HHMMSS/`, ignoré par Git, hors historique. Options utiles : `--hors-ligne` (cache seul, aucun appel réseau), `--sans-optimisation` (tout préparer sans lancer le solveur).

Les sessions retenues dans la page figurent dans le ticket (`lieu:type`). Pour repartir de ces sessions et seulement réaffecter les communes : commande `reassign` de l'optimiseur (`docs/outils/methodes-de-resolution.md`).

## 3. Mettre à jour les données de la page

```bash
python3 outils/web/construire_donnees.py   # web/donnees/*.json depuis le cache et le référentiel
node --test web/tests/moteur.test.js        # tests du moteur de la page
```
