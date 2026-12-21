# Relais du calcul en ligne

Permet au maître de stage (ou à toute personne autorisée) de lancer lui-même le **calcul définitif** (`ear campagne` : contrôle, trajets, CP-SAT) depuis la page web, sans compte GitHub et sans que Timo allume son ordinateur.

```
page publique ──bouton──► relais (Cloudflare Worker, derrière Cloudflare Access)
                              │  code à usage unique par e-mail, liste d'adresses
                              │  garde le fichier (KV, effacé à la fin du calcul)
                              ▼
                 action « Calcul en ligne » du dépôt PRIVÉ (workflow_dispatch)
                              │  lit la demande et le fichier auprès du relais
                              │  lance ear campagne dans un dossier temporaire
                              ▼
                 résultats (Excel, carte, rapport, journal) renvoyés au relais
                              ▼
                 la personne les télécharge sur la page du relais (30 jours)
```

Garanties :

- **Aucun jeton dans la page.** Le jeton GitHub n'existe que dans les secrets du relais ; il ne peut que lancer des actions sur le seul dépôt privé.
- **Seules les adresses choisies** passent : Cloudflare Access n'envoie un code qu'aux adresses de sa liste, et le relais revérifie lui-même le jeton d'Access (signature, audience, date) et l'adresse (secret `AUTORISES`).
- **Le fichier ne va dans aucun dépôt.** Il passe du relais à la machine de GitHub, qui calcule dans un dossier temporaire ; ni commit, ni artefact, ni affichage dans le journal. Le relais l'efface dès la fin du calcul (7 jours au plus sinon).
- **Chacun ne voit que ses demandes**, et les résultats sont toujours servis en pièce jointe.
- **Coût nul** : offres gratuites de Cloudflare (Workers, KV, Zero Trust jusqu'à 50 personnes) et crédit de calcul inclus de GitHub pour les dépôts privés. Le relais limite à 4 calculs par personne et par 24 h (`LIMITE_JOUR`).

Fichiers : `code/relais/src/worker.js` (relais et sa page), `code/relais/executer.py` (côté machine), `.github/workflows/calcul-en-ligne.yml` (action, dépôt privé seulement), `code/relais/wrangler.toml` (déploiement).

## Mise en place (une fois, environ 30 minutes)

Prérequis : Node.js 20 ou plus, un compte Cloudflare gratuit. Les commandes se lancent dans `code/relais/`. L'action doit être sur `main` (après fusion de la PR) pour pouvoir être lancée.

### 1. Cloudflare : stockage et équipe Zero Trust

1. `npx wrangler login` (ouvre le navigateur).
2. `npx wrangler kv namespace create DONNEES` : recopier l'identifiant affiché dans `wrangler.toml` (`id = "…"`).
3. Tableau de bord Cloudflare → **Zero Trust** : choisir un nom d'équipe et l'offre **Free** (Cloudflare peut demander une carte bancaire même pour l'offre gratuite). Recopier `https://<nom-equipe>.cloudflareaccess.com` dans `ACCESS_EQUIPE` de `wrangler.toml`.
4. Zero Trust → Réglages → Authentification : vérifier que **One-time PIN** est activé.

### 2. Déployer le relais

1. `npx wrangler deploy` : note l'adresse affichée, du type `https://ear-relais.<sous-domaine>.workers.dev`.
2. Tableau de bord → Workers → `ear-relais` → Réglages → Domaines et routes → `workers.dev` → **Activer Cloudflare Access**. Puis dans Zero Trust → Access → Applications, ouvrir l'application créée :
   - règle **Allow**, Include → *Emails* : les adresses autorisées (la tienne et celle du maître de stage) ;
   - recopier l'**Application Audience (AUD) Tag**.
3. Zero Trust → Access → **Service credentials** → *Service Tokens* → créer `github-calcul` ; garder le *Client ID* et le *Client Secret* (affiché une seule fois). Dans l'application, ajouter une règle **Service Auth**, Include → *Service Token* `github-calcul`.

### 3. Jeton GitHub (lancer l'action)

GitHub → Settings → Developer settings → **Fine-grained tokens** → Generate :

- Repository access : **Only select repositories** → le dépôt privé du stage seulement ;
- Permissions : **Actions : Read and write** (Metadata en lecture s'ajoute tout seul), rien d'autre ;
- Expiration : un an au plus ; noter la date pour le renouveler.

### 4. Secrets du relais

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # → RELAIS_SECRET, à garder pour l'étape 5
npx wrangler secret put RELAIS_SECRET
npx wrangler secret put GITHUB_JETON      # le jeton de l'étape 3
npx wrangler secret put ACCESS_AUD        # l'AUD Tag de l'étape 2
npx wrangler secret put AUTORISES         # adresses séparées par des virgules (les mêmes que dans Access)
```

### 5. Secrets du dépôt privé

Dépôt privé → Settings → Secrets and variables → Actions :

- secrets : `RELAIS_SECRET` (le même qu'à l'étape 4), `CF_ACCESS_CLIENT_ID`, `CF_ACCESS_CLIENT_SECRET` (étape 2.3) ;
- variable (onglet *Variables*) : `RELAIS_URL` = l'adresse du relais.

Settings → Billing → **Budgets** : laisser un budget Actions de 0 $ avec arrêt au plafond, pour qu'un dépassement du crédit inclus arrête les calculs au lieu de les facturer.

### 6. Bouton sur la page

Dans `web/index.html`, mettre l'adresse du relais dans `<meta name="relais-calcul" content="…">`, puis republier la copie publique (`outils/publier/exporter.py`). Tant que ce champ est vide, le bouton est masqué et seul l'envoi par e-mail est proposé.

### 7. Essai

Ouvrir l'adresse du relais, se connecter avec le code reçu, lancer un **essai** avec un petit fichier. Suivre l'exécution dans l'onglet *Actions* du dépôt privé ; le résultat apparaît sur la page du relais.

## Au quotidien

- **Ajouter ou retirer une personne** : modifier la règle *Allow* de l'application Access **et** le secret `AUTORISES` (`npx wrangler secret put AUTORISES`). Retirer l'adresse d'un seul des deux suffit à bloquer.
- **Un calcul en échec** : GitHub envoie un e-mail à Timo ; le journal de l'exécution est dans l'onglet *Actions* du dépôt privé, et les messages du calcul sont aussi sur la page du relais.
- **Tout couper** : supprimer le jeton GitHub (Settings → Fine-grained tokens), ou `npx wrangler delete`.
- **Renouveler le jeton** avant son expiration : nouveau jeton, puis `npx wrangler secret put GITHUB_JETON`.

## Limites connues

- Les trajets IGN absents du cache sont recalculés à chaque fois (5 par seconde) et ne sont pas gardés : pousser le précalcul régional sur `main` évite presque tous ces appels.
- La machine de GitHub (2 cœurs) est sans doute moins rapide qu'un ordinateur récent : en 20 min, le CP-SAT peut finir un peu plus loin de l'optimum. À comparer une fois avec la solution de référence.
- Les machines de GitHub partagent leurs adresses IP : quelques appels IGN peuvent échouer ; il suffit alors de relancer.

## Tests

```bash
node --test code/relais/tests/worker.test.js      # relais : Access, demandes, machine, droits
python -m pytest -q code/relais/tests             # côté machine (ear_campagne installé)
```
