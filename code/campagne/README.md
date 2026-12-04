# ear-campagne

Campagnes annuelles EAR (spécification : `01-pilotage/campagnes-annuelles.md`).

```bash
python -m pip install -e "code/campagne[tableurs]"
ear controler communes_ear2028.ods --annee 2028          # contrôle + enrichissement
ear controler communes_ear2028.ods --annee 2028 --hors-ligne --sortie calcul/
python -m pytest -q   # depuis code/campagne
```

Le cœur (`communes.py`, `referentiel.py`) n'utilise que la bibliothèque standard,
pour tourner aussi dans la page web (Pyodide).
