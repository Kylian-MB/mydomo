# À distance, c'est Domo qui juge

Décidé le 2026-12-02. État : en vigueur, construit à l'étape 3 de la restructuration (0.19.0).

## Tes mots

> « Cela repart au jugement de Domo, qui jugera en fonction du contexte, un enfant qui viens de sortir
> (seul) et qui a oublié d'éteindre une lumière ou d'allumer l'alarme peu être jugé par Domo comme une
> demande cohérente » (2026-12-02)

## Ce que ça veut dire

L'accès naturel vaut là où la personne se trouve. Quand quelqu'un qui vit ici n'est pas à la maison :

- il n'a pas de clé « la maison à distance » donnée d'office, même un adulte ;
- sa demande n'est pas refusée pour autant : Domo la juge avec le contexte. Qui est-ce, d'où il vient de
  partir, ce qu'il demande, si cela se tient ;
- une clé donnée exprès, ou un verrou, passent avant ce jugement.

Exemple : un enfant vient de sortir seul et demande d'éteindre la lumière qu'il a oubliée. La demande se
tient, Domo la fait.

## Où ça se voit

- `access/level0.py` : loin de la maison, l'accès naturel ne donne que ce qui est à soi, une clé
  « sur place » ne vaut pas, et le reste va au juge (`access/judge.py`).
- L'analyse : `docs/superpowers/specs/2026-12-02-analyse-et-projet-de-restructuration.md`, partie 4.1.
- Il faut d'abord savoir qui est où : la présence de l'étape 2,
  `docs/superpowers/specs/2026-12-05-etape-2-la-maison-et-la-bibliotheque-design.md`, partie 3.5.
- La conception de l'étape : `docs/superpowers/specs/2026-12-06-etape-3-l-acces-naturel-design.md`, partie 3.6.
