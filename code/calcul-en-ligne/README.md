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
- **L'action** revérifie chaque demande (identifiant, année, règles, nom et taille du fichier) : rien de ce que dépose la page n'est exécuté ni collé dans une commande. Le programme `executer.py` est pris dans le dépôt public, jamais dans le dépôt des calculs, où le jeton peut écrire ; les liens symboliques y sont désactivés. Un calcul à la fois, 6 par 24 heures au plus.
- **En cas de fuite du mot de passe** : quelqu'un pourrait en extraire le jeton, donc lire, modifier ou effacer tout le dépôt des calculs (demandes, résultats, historique) et lancer des calculs. La limite de 6 par 24 heures protège des erreurs, pas d'une personne malveillante : elle se lit dans des `etat.json` que le jeton peut modifier. Le dépôt privé du stage et le dépôt public restent hors d'atteinte. On coupe tout en supprimant le jeton.

Fichiers : `web/calcul-en-ligne.js` (chiffrement, API GitHub), `web/app.js` (étape 3 et section « Calculs en ligne »), `web/acces.html` (préparation de l'accès), `code/calcul-en-ligne/depot-calculs/` (action, recopiée dans le dépôt des calculs, et `executer.py`, lu dans le dépôt public).

## Mise en place (une fois, environ 5 minutes)

1. **Créer le jeton** (connecté à GitHub) avec ce lien pré-rempli : <https://github.com/settings/personal-access-tokens/new?name=Calcul+en+ligne+EAR&description=Page+web+%E2%86%92+d%C3%A9p%C3%B4t+ear-calculs&expires_in=366&contents=write>. Sous *Repository access*, choisir **Only select repositories** → `ear-calculs` (le lien ne peut pas le pré-choisir). **Vérifier le champ *Expiration*** : malgré `expires_in=366` dans le lien, GitHub a proposé 30 jours le 22/12/2026 ; choisir *Custom* et une date dans un an (le maximum). Puis *Generate token* et copier le jeton (`github_pat_…`).
2. **Le chiffrer** : ouvrir `web/acces.html` (sur la page publique : `…/acces.html`), coller le jeton, cliquer sur « Vérifier et chiffrer ». La page vérifie auprès de GitHub que le jeton ouvre le dépôt des calculs et aucun autre dépôt privé (elle ne voit pas s'il ouvre en écriture un dépôt **public** : d'où *Only select repositories*), puis affiche le **mot de passe** et l'**accès chiffré**.
3. Placer l'accès chiffré dans `web/donnees/acces.json` (ou l'envoyer à Claude), puis republier la page publique.
4. Envoyer le mot de passe par e-mail aux personnes autorisées.

## Au quotidien

- **Suivre** : onglet *Actions* du dépôt `ear-calculs` ; un calcul en échec envoie un e-mail de GitHub à Timo. Les demandes et résultats sont dans `demandes/`.
- **Changer le mot de passe** (par exemple si une personne ne doit plus avoir accès) : supprimer le jeton, en créer un nouveau et refaire les étapes 2 à 4.
- **Renouveler le jeton** avant son expiration (date visible dans GitHub → Settings → Fine-grained tokens ; GitHub prévient aussi par e-mail) : même chose. La page signale un jeton expiré par « Accès refusé par GitHub ».
- **Modifier l'action** : changer `code/calcul-en-ligne/depot-calculs/` dans ce dépôt, puis recopier `calcul.yml` et `README.md` dans `ear-calculs` ; `executer.py` et `code/contraintes.txt` suivent la republication du dépôt public. Si `calcul.yml` utilise un nouveau fichier du dépôt public, republier d'abord celui-ci.
- **Une fois par an, avant la campagne** : relire les versions Python figées dans `code/contraintes.txt` (mode d'emploi en tête du fichier), puis faire un essai depuis la page.

## Limites

- Un mot de passe commun : pas d'accès par personne (le relais Cloudflare de D-042 le permettait, au prix d'un compte de plus).
- **Durée** : 20 min quand tous les trajets sont connus. Une liste nouvelle demande encore à l'IGN les trajets que le précalcul régional ne couvre pas (vers les communes de moins de 500 habitants, ou à plus de 50 km) : environ 28 000 pour 543 communes, soit à peu près 1 h 35 de plus à 5 par seconde. Le précalcul est lu dans `web/donnees/trajets/` (le dépôt public n'a pas les caches régionaux).
- Les trajets calculés sont gardés d'une demande à l'autre (`actions/cache`, effacé par GitHub après 7 jours sans calcul) : relancer la même liste ne redemande rien.
- Au bout de 3 h 40, le calcul est arrêté et la page affiche « Échec » ; relancer reprend avec les trajets déjà obtenus, gardés même si le programme est tué. Une panne avant le calcul (installation) ou un résultat resté non publié sont aussi rattrapés en fin d'exécution (`executer.py --interrompu`). Seul cas non couvert : GitHub ne lance pas l'action du tout, ou ne peut pas lire le dépôt public.
- Le code vient du dépôt public, qui doit donc être à jour (export).
- Les lieux **imposés** sur la page sont transmis au solveur ; ceux ajoutés ou retirés à la main ne le sont pas (la page le signale).
- La machine de GitHub (2 cœurs) est sans doute moins rapide qu'un ordinateur récent : en 20 min, le CP-SAT peut finir un peu plus loin de l'optimum.

## Tests

```bash
node --test web/tests/calcul-en-ligne.test.js     # chiffrement, appels à l'API GitHub
node --test code/calcul-en-ligne/tests/acces.test.js   # jeton trop large refusé
python -m pytest -q outils/publier/tests           # garde-fou de l'export (dépôt privé)
python -m pytest -q code/calcul-en-ligne/tests    # action : contrôles, états, limite (ear_campagne installé)
```
