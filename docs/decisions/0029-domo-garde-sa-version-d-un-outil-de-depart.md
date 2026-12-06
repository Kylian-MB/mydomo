# Domo garde sa version d'un outil de départ

Décidé le 2026-12-05 (les outils de départ eux-mêmes : 2026-11-17). État : en vigueur, à construire
(étape 2 de la restructuration).

## Tes mots

> « je changerai peut-être d'avis après » (2026-11-17, sur les outils de départ)

> « Domo garde le sien » (2026-12-05)

## Ce que ça veut dire

- Un outil de départ est livré avec le projet, sous la même forme qu'un outil que Domo se crée. Domo peut
  le lire, le changer, le remplacer.
- Il n'est pas actif tant que rien n'est branché : à l'installation, Domo sait seulement qu'il « sait se
  brancher à Home Assistant ».
- Si Domo a changé un outil de départ et que le projet en livre une version plus récente, il garde la
  sienne. Il est prévenu qu'une nouvelle existe, et juge s'il la reprend.

## Où ça se voit

- `docs/superpowers/specs/2026-12-05-etape-2-la-maison-et-la-bibliotheque-design.md`, parties 3.2 et 3.3.
- Aujourd'hui, aucun outil n'est livré : `madetools/` ne contient que ce que Domo construit.
