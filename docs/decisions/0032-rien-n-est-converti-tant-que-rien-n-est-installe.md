# Tant que rien n'est installé pour de vrai, rien n'est converti

Décidé le 2026-11-03. État : en vigueur, jusqu'à ta première installation réelle. Page écrite après coup,
le 2026-12-06.

## Tes mots

> « On les oublie. De toute façon [Domo] n'est encore implémenté nulle part. » (2026-11-03, à la
> question : que faire des anciens réglages après la mise à jour ? Tu disais son ancien nom.)

## Ce que ça veut dire

- Une version qui change la forme des données ne convertit pas les anciennes : ni les réglages, ni les
  règles de droits.
- Une migration doit seulement marcher sur une base de développement.
- Ton instance d'essai n'est pas une installation réelle. À l'étape 3, les droits que tu y as donnés ne
  sont pas repris ; les personnes, la mémoire et les outils restent.
- Dès que tu installes Domo pour de vrai, cette page ne vaut plus : chaque mise à jour devra garder les
  données.

Encore ouvert : réunir toutes les migrations en une seule à l'étape 5. Cela remettrait à zéro la base de
ton instance d'essai ; c'est à trancher avec toi à ce moment-là.

## Où ça se voit

- `docs/superpowers/specs/2026-12-06-etape-3-l-acces-naturel-design.md`, partie 3.10.
- `docs/architecture.md`, partie 7, ligne de l'étape 5.
