# Le problème

## Besoin métier

Pour l'**enquête annuelle de recensement 2027** (EAR), chaque petite commune désigne un ou deux **coordonnateurs communaux** (CC) qu'il faut former. La direction régionale organise des **sessions de formation**, chacune accueillie par une commune **pivot**. Il faut décider :

- quelles sessions ouvrir, et dans quelles communes pivots ;
- à quelle session rattacher chacune des 543 communes (342 PC, 201 TPC, 573 CC au total) ;

en respectant un **temps de trajet maximal** vers le pivot, une **capacité** et un **remplissage minimal** par session, un **budget** de sessions PC et TPC, et en évitant les pivots trop petits. Définitions : glossaire.

## Formulation en une phrase

Un problème d'**affectation avec ouverture de sites** (proche du *capacitated facility location*) : minimiser le temps de trajet total pondéré par le nombre de CC, plus des pénalités d'éligibilité des pivots et de mixité, sous contraintes dures d'affectation, de capacité, de budget et de types de session.

## Chaîne de traitement

1. Données d'entrée : donnees-entree et [temps-de-trajet](../../docs/donnees/temps-de-trajet.md).
2. Préparation : [preparation-donnees](../../docs/donnees/preparation-donnees.md).
3. Paramètres dérivés : [ensembles-et-parametres](../../docs/modele/ensembles-et-parametres.md).
4. Modèle : [variables-et-objectif](../../docs/modele/variables-et-objectif.md) et [contraintes](../../docs/modele/contraintes.md).
5. Résolution : [solveur-cp-sat](../../docs/modele/solveur-cp-sat.md), avec [assouplissements](../../docs/modele/assouplissements.md) si besoin.
6. Contrôle : [validation](../../docs/modele/validation.md).
7. Restitution : [exports-et-carte](../../docs/outils/exports-et-carte.md).
8. Revue métier : [surcouche-metier](../../docs/modele/surcouche-metier.md).

Trois niveaux à ne jamais confondre :

- les **contraintes dures** définissent ce qui est faisable ([contraintes](../../docs/modele/contraintes.md)) ;
- les **pénalités** de l'objectif départagent les solutions faisables ([variables-et-objectif](../../docs/modele/variables-et-objectif.md)) ;
- les **alertes et propositions** aident l'humain mais ne changent rien à la solution ([exports-et-carte](../../docs/outils/exports-et-carte.md), [surcouche-metier](../../docs/modele/surcouche-metier.md)).

Ce que le modèle ne fait pas : [limites-du-modele](../../docs/modele/limites-du-modele.md).
