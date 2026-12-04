# Installation

Python 3.12 ou plus récent. Pas besoin de droits administrateur (`--user` sinon).

Installation en une fois, depuis la racine du dépôt, dans un environnement virtuel :

```bash
python -m venv .venv
# Linux / macOS : source .venv/bin/activate   Windows : .venv\Scripts\activate
python -m pip install -U pip setuptools wheel
python -m pip install -e "code/optimiseur[dev,xlsx]" -e "code/temps-trajet[dev]"
python lancer.py mini-test
```

Puis [methodes-de-resolution](../../docs/outils/methodes-de-resolution.md). Détail par paquet :

```bash
# Optimiseur (OR-Tools, PyYAML, openpyxl pour l'export Excel)
cd code/optimiseur
python -m pip install -e ".[dev,xlsx]"
cc-formation-optimizer --help

# Temps de trajet et bac à sable (pandas, odfpy, httpx, typer…)
cd ../temps-trajet
python -m pip install -e ".[dev]"
travel-times --help
```

Les deux packages sont indépendants : on peut n'installer que l'optimiseur si les matrices de temps existent déjà (inventaire-donnees).

Sous Windows PowerShell, ne pas couper les commandes avec `\` (utiliser une seule ligne ou l'accent grave).

Tests : `python -m pytest` dans chacun des deux dossiers (91 tests pour l'optimiseur, 46 pour les temps de trajet le 03/12/2026). Ils tournent aussi automatiquement sur GitHub à chaque modification.

Si l'installation de `odfpy` échoue (« Could not build wheels »), mettre à jour les outils d'installation dans un environnement virtuel : `python -m venv .venv`, l'activer, puis `python -m pip install -U pip setuptools wheel`.

Ensuite : [commandes-optimiseur](../../docs/outils/commandes-optimiseur.md) ou, pour être guidé pas à pas, execution-guidee.
