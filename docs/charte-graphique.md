# Charte graphique

**L'idée** : un lieu de formation et les communes qui le rejoignent forment une étoile. Tout le reste en découle : le signe de la barre du haut, le dessin d'ouverture, les étapes reliées par une ligne comme les arrêts d'un trajet.

## Couleurs

Chaque couleur a un seul rôle.

| Couleur | Clair | Sombre | Son rôle |
| --- | --- | --- | --- |
| Bleu | `#0f417a` | `#a9c8ee` (texte), `#2a6ab5` (bouton) | Les communes, les titres de tableau, les actions |
| Nuit | `#0b2b52` | `#0b2b52` | Grands fonds : ouverture, barre du haut, pied de page, ligne d'état |
| Ciel | `#a9c8ee` | `#35588a` (ligne) | Communes et traits sur fond nuit, ligne des étapes |
| Orange | `#ff874d` | `#ff874d` | Le lieu de formation, et l'étape où l'on est. Rien d'autre |
| Teinte | `#edf3fa` | `#12294a` | Zones à remplir et encadrés |

Vert, ocre et rouge ne servent qu'aux messages : règle respectée, à vérifier, erreur. L'orange n'est jamais une alerte, et un texte orange sur fond blanc serait illisible : l'orange est un fond, avec un texte nuit.

Sur la carte des résultats, chaque session garde sa propre couleur, parce qu'il faut les distinguer. Le lieu s'y reconnaît à son gros point cerclé de blanc, et le fond de carte est adouci pour laisser passer les liens devant. Le marron reste réservé aux massifs.

## Texte

- **Barlow Semi Condensed**, gras, pour les titres et les grands chiffres. Son dessin vient des panneaux de route et des plaques d'immatriculation : l'outil parle de trajets.
- **Inter** pour tout le reste.

Les deux sont libres (OFL) et embarquées dans `web/vendor/`.

## Formes

- Angles de 6 px, traits nets, aplats. Les points sont ronds : une commune, un lieu, une étape.
- Les sections se suivent sur une ligne, sans cartes ni ombres. Les chiffres clés tiennent sur une rangée séparée par des filets.
- Une seule animation, en plus du rond d'attente : les traits de l'ouverture partent des lieux vers les communes, une fois. Elle s'arrête si l'utilisateur a demandé moins d'animations.

## L'illustration d'ouverture

`web/images/region.svg` place les communes d'Auvergne-Rhône-Alpes à leurs vraies coordonnées. Les lieux et les rattachements sont inventés : ce n'est pas un résultat. Elle se redessine avec `outils/web/dessiner_region.py`. Décision : D-051.

## À éviter

- Logo, nom ou symbole de l'Insee ou de l'État dans le style, DSFR, police Marianne : l'outil n'est pas un site officiel.
- Dégradés, ombres portées, boutons en pilule, icônes décoratives.
- L'orange pour attirer l'œil.

Les styles sont dans `web/index.html` (variables au début) et `web/acces.html`. La carte en image reprend le fond nuit et les deux polices (`web/app.js`).
