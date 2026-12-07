# Domo garde sa version d'un outil de départ

Décidé le 2026-12-05 (les outils de départ eux-mêmes : 2026-11-17). État : en vigueur, construit à
l'étape 2 de la restructuration (0.18.0).

Précisée par : la décision 0033 (le projet livre des moyens ; un outil de départ n'a aucun privilège).

## Tes mots

> « je changerai peut-être d'avis après » (2026-11-17, sur les outils de départ)

> « Domo garde le sien » (2026-12-05)

## Ce que ça veut dire

- Un outil de départ est livré avec le projet, sous la même forme qu'un outil que Domo se crée. Domo peut
  le lire, le changer, le remplacer.
- Il n'est pas actif tant que rien n'est branché : à l'installation, Domo sait seulement qu'il « sait se
  brancher à Home Assistant ».
- Depuis le 2026-12-06 : un outil de départ ne se sert que de moyens que Domo a aussi pour ses propres
  outils. Aucun autre outil tout fait n'est livré ; plus tard, ils viendront comme des plugins qu'on
  partage (décision 0033).
- Si Domo a changé un outil de départ et que le projet en livre une version plus récente, il garde la
  sienne. Il est prévenu qu'une nouvelle existe, et juge s'il la reprend.

## Où ça se voit

- `docs/superpowers/specs/2026-12-05-etape-2-la-maison-et-la-bibliotheque-design.md`, parties 3.2 et 3.3.
- `madetools/starters.py` : l'installation d'un outil livré, « Domo garde le sien », et l'outil
  `tool_take_starter` pour reprendre la version du projet. `starter_tools/home/` : le seul outil livré.
- Limite à la 0.18.0 : `home` pèse 37 000 caractères, et un outil que Domo écrit en a 20 000 au plus au
  départ (le réglage `code_chars`). Pour garder une version changée de `home`, il faut monter ce
  réglage, ou que sa version soit plus courte.
