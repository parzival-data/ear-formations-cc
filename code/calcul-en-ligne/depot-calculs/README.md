# Calculs en ligne des formations EAR (dépôt privé)

Ce dépôt reçoit les demandes de calcul déposées par la page web et en garde l'historique.

- `demandes/<identifiant>/` : `demande.json` (année, règles, remarque), le fichier des communes, puis `etat.json` et `resultats/` (classeur, carte, rapport, journal) écrits par l'action.
- `.github/workflows/calcul.yml` : se lance à chaque nouvelle demande, prend le code du dépôt public `ear-formations-cc` et lance `ear campagne` (contrôle, trajets, CP-SAT) avec l'`executer.py` de ce dépôt public.

Ce dépôt ne contient aucun code exécuté : le jeton de la page peut y écrire, donc un programme rangé ici pourrait être remplacé par quiconque a le mot de passe.

Ne pas modifier l'action ici : sa source est `code/calcul-en-ligne/depot-calculs/` dans le dépôt privé du stage.

La page écrit dans ce dépôt avec un jeton GitHub à grain fin limité à ce seul dépôt (droit « Contents » en écriture), chiffré dans la page par un mot de passe (AES-GCM, clé tirée par PBKDF2). Retirer l'accès à tout le monde : supprimer ce jeton dans les réglages GitHub.
