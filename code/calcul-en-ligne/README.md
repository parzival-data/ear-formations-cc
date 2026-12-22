# Calcul en ligne (GitHub seul)

Permet au maître de stage (ou à toute personne qui a le mot de passe) de lancer lui-même le **calcul définitif** (`ear campagne` : contrôle, trajets, CP-SAT) depuis la page web, sans compte et sans que Timo allume son ordinateur. Aucun service en dehors de GitHub.

```
page publique ── mot de passe ──► déchiffre le jeton (dans le navigateur)
      │  dépose demandes/<id>/communes_*.csv puis demande.json (API GitHub)
      ▼
dépôt PRIVÉ parzival-data/ear-calculs ── action « Calcul » ──► code du dépôt public
      │  etat.json « en cours », ear campagne, resultats/, etat.json final
      ▼
la page relit etat.json toutes les 30 s et propose les téléchargements
```

## Ce qui protège quoi

- **Le jeton** ne vaut que pour le dépôt des calculs (droit *Contents* en écriture) : ni le dépôt privé du stage, ni le dépôt public. Il est chiffré dans `web/donnees/acces.json` (AES-GCM, clé PBKDF2-SHA-256 à 600 000 tours) par un mot de passe aléatoire de 20 caractères (environ 99 bits) : impossible à deviner, même en essayant hors ligne.
- **Le fichier** ne va que dans le dépôt privé des calculs, qui garde l'historique des demandes.
- **L'action** revérifie chaque demande (identifiant, année, règles, nom et taille du fichier) : rien de ce que dépose la page n'est exécuté ni collé dans une commande. Un calcul à la fois, 6 par 24 heures au plus.
- **En cas de fuite du mot de passe** : quelqu'un pourrait lire les fichiers de communes et les résultats du dépôt des calculs, et lancer des calculs (crédit gratuit de GitHub, au plus 6 par jour). On coupe tout en supprimant le jeton.

Fichiers : `web/calcul-en-ligne.js` (chiffrement, API GitHub), `web/app.js` (étape 3 et section « Calculs en ligne »), `web/acces.html` (préparation de l'accès), `code/calcul-en-ligne/depot-calculs/` (action et `executer.py`, recopiés dans le dépôt des calculs).

## Mise en place (une fois, environ 5 minutes)

1. **Créer le jeton** (connecté à GitHub) avec ce lien pré-rempli : <https://github.com/settings/personal-access-tokens/new?name=Calcul+en+ligne+EAR&description=Page+web+%E2%86%92+d%C3%A9p%C3%B4t+ear-calculs&expires_in=366&contents=write>. Sous *Repository access*, choisir **Only select repositories** → `ear-calculs` (le lien ne peut pas le pré-choisir). **Vérifier le champ *Expiration*** : malgré `expires_in=366` dans le lien, GitHub a proposé 30 jours le 22/12/2026 ; choisir *Custom* et une date dans un an (le maximum). Puis *Generate token* et copier le jeton (`github_pat_…`).
2. **Le chiffrer** : ouvrir `web/acces.html` (sur la page publique : `…/acces.html`), coller le jeton, cliquer sur « Vérifier et chiffrer ». La page vérifie le jeton auprès de GitHub, puis affiche le **mot de passe** et l'**accès chiffré**.
3. Placer l'accès chiffré dans `web/donnees/acces.json` (ou l'envoyer à Claude), puis republier la page publique.
4. Envoyer le mot de passe par e-mail aux personnes autorisées.

## Au quotidien

- **Suivre** : onglet *Actions* du dépôt `ear-calculs` ; un calcul en échec envoie un e-mail de GitHub à Timo. Les demandes et résultats sont dans `demandes/`.
- **Changer le mot de passe** (par exemple si une personne ne doit plus avoir accès) : supprimer le jeton, en créer un nouveau et refaire les étapes 2 à 4.
- **Renouveler le jeton** avant son expiration (date visible dans GitHub → Settings → Fine-grained tokens ; GitHub prévient aussi par e-mail) : même chose. La page signale un jeton expiré par « Accès refusé par GitHub ».
- **Modifier l'action** : changer `code/calcul-en-ligne/depot-calculs/` dans ce dépôt, puis recopier les fichiers dans `ear-calculs`.

## Limites

- Un mot de passe commun : pas d'accès par personne (le relais Cloudflare de D-042 le permettait, au prix d'un compte de plus).
- Les trajets IGN absents du cache sont recalculés à chaque fois (5 par seconde) et ne sont pas gardés ; le code vient du dépôt public, qui doit donc être à jour (export).
- La machine de GitHub (2 cœurs) est sans doute moins rapide qu'un ordinateur récent : en 20 min, le CP-SAT peut finir un peu plus loin de l'optimum.

## Tests

```bash
node --test web/tests/calcul-en-ligne.test.js     # chiffrement, appels à l'API GitHub
python -m pytest -q code/calcul-en-ligne/tests    # action : contrôles, états, limite (ear_campagne installé)
```
