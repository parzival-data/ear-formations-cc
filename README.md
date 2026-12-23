# Formations des coordonnateurs communaux (EAR)

Outil de répartition des coordonnateurs communaux (CC) de l'enquête annuelle de recensement (EAR) en sessions de formation, conçu par Timo Nogier (ENSAI) pendant son stage de première année à l'Insee, direction régionale Auvergne-Rhône-Alpes (juin-juillet 2026), puis repris en décembre 2026.

- **Utiliser la page web** (aucune installation) : voir [docs/utilisation.md](docs/utilisation.md).
- **Comprendre le code** : [docs/architecture.md](docs/architecture.md), puis le modèle mathématique dans [docs/modele/](docs/modele/probleme.md).
- **Installer et lancer le code** : [docs/outils/installation.md](docs/outils/installation.md).

## En bref

Chaque commune envoie 1 ou 2 coordonnateurs (2 au-delà de 5 000 habitants) en formation dans une commune d'accueil, le lieu de formation (« pivot » dans le code). Le modèle choisit ces lieux et l'affectation des communes en minimisant le temps de trajet, sous contraintes (trajet maximal, taille des sessions, nombre de sessions, sessions réservées aux petites communes « TPC »).

| Dossier | Contenu |
|---|---|
| `web/` | Page web : contrôle du fichier des communes, répartition rapide dans le navigateur, tableau Excel et carte, calcul définitif en ligne |
| `code/campagne/` | Commande `ear` : contrôle et enrichissement du fichier, campagne complète |
| `code/optimiseur/` | Modèle exact CP-SAT (OR-Tools) et réaffectation par flot |
| `code/temps-trajet/` | Temps de trajet routiers (IGN Géoplateforme), cache commun |
| `campagnes/` | Référentiel des communes et cache des temps de trajet |
| `docs/` | Documentation |

Ce dépôt est une copie publique générée automatiquement : les modifications se font dans le dépôt de travail (privé), puis sont recopiées ici. Il ne contient aucune donnée de travail interne : ni catégories PC/TPC, ni territoires, ni résultats du stage. Dans la documentation, les identifiants D-xxx (décisions) et Qxx (questions), ainsi que les chemins `donnees/`, `05-resultats/` ou `08-archives/`, renvoient au dépôt de travail et ne sont pas publiés ici.

## Sources des données

Temps de trajet : IGN Géoplateforme, service d'itinéraire. Communes, population et coordonnées : geo.api.gouv.fr. Fonds de carte : © les contributeurs d'OpenStreetMap. Bibliothèques de la page : SheetJS (Apache 2.0), Leaflet (BSD-2).

## Licence

Code et documentation sous licence MIT (voir [LICENSE](LICENSE)) : chacun peut les réutiliser, les modifier et les redistribuer en citant l'auteur. Les données publiques reprises ici gardent la licence de leur source (IGN, geo.api.gouv.fr, OpenStreetMap).
