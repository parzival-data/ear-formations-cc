# Surcouche métier post-optimisation

Étape optionnelle après résolution, [validation](../../docs/modele/validation.md) et export (D-011). Elle relit `solutions/sessions.csv` et `solutions/communes_affectees.csv`, détecte des situations à arbitrer et écrit des **propositions** dans un dossier séparé. Elle ne crée pas de variable, ne relance pas le solveur et ne modifie jamais les exports d'origine.

Code : `code/optimiseur/src/cc_formation_optimizer/business_postprocess/rules.py` (règles), `code/optimiseur/src/cc_formation_optimizer/business_postprocess/runner.py` (orchestration). Commande `postprocess-business-rules` ([commandes-optimiseur](../../docs/outils/commandes-optimiseur.md)).

| ID | Règle | Proposition |
|---|---|---|
| R1 | Session TPC dont le pivot ne participe pas à la session | Proposer un pivot **interne** qui minimise le temps de trajet total des communes participantes. Lien avec Q02. |
| R2 | Commune pivot absente de sa propre session | Proposer de la **rattacher** à sa session, même si certaines limites du modèle sont dépassées. Lien avec Q01. |
| R3 | Commune plus proche d'un autre pivot ouvert de même type | Proposer une **réaffectation** si le gain atteint `--min-travel-time-gain-min` (5 min par défaut). |

Chaque proposition recalcule les charges en CC, les temps avant/après, le gain, et indique si les contraintes vérifiables localement restent respectées (`model_constraints_respected`, `warning`). Les propositions sont **indépendantes** : `conflict_hint` signale quand une même commune ou session apparaît dans plusieurs propositions.

Sorties : `business_reallocation_proposals.csv` (détail) et `business_reallocation_summary.csv` (synthèse par règle).

Ces règles ne sont pas reprises par la page web ni lancées par `ear campagne` (campagnes-annuelles) : on les demande à part, après le calcul exact.
