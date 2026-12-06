# Tout ce qu'une page montre peut se dire, et la voix passe d'abord par la page

Décidé le 2026-11-11, complété le 2026-11-12 et le 2026-11-23. État : en vigueur ; l'application
installée sur un ordinateur : plus tard.

## Tes mots

> « Page Web dans un premier temps, mais plus tard, un autre chantier créera l'application qui permettra
> aussi à Domo de contrôler l'ordinateur et voir ce qu'il y a dessus ou d'afficher des choses dessus,
> plan, graphiques ou autre » (2026-11-23)

## Ce que ça veut dire

- Rien ne dépend d'une carte ou d'un bouton. La demande, son détail, le oui ou le non et le résultat
  doivent pouvoir se dire et s'entendre.
- On ne construit rien qui n'existe que sous forme de carte : le sens reste dans des données que Domo
  peut dire.
- Ce qui ne peut pas se dire (une clé, un secret) garde un autre chemin : le formulaire sûr de la page.
- Sur un ordinateur, la voix passe par la page. Le micro reste ouvert tant que la page l'est et que la
  voix est allumée ; Domo juge si c'est à lui qu'on parle.
- Plus tard, une application installée lui permettra de voir l'ordinateur, de le contrôler et d'y
  afficher une interface faite pour chaque personne.

## Où ça se voit

- `channels/voice/` : le canal de la voix. `channels/voice/attention.py` : « est-ce pour moi ? ».
- `conversation/cards.py` : ce qu'une carte montre, gardé en données.
- `packages/domo-speech/` et `packages/domo-talk/` : la parole, et parler à Domo hors de la page.
