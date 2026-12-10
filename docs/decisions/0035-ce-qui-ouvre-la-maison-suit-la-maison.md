# Ce qui ouvre la maison suit la maison

Décidé le 2026-12-08. État : en vigueur ; la clé « sur place » est construite à l'étape 3 de la
restructuration (0.19.0) ; Domo qui pose la question une fois par chose : à construire (étape 4).

Précise : la décision 0023 (l'accès naturel : ce qu'une personne peut déjà faire de ses mains).

## Tes mots

> « Cela dépend, peut-être qu'il y a toujours une clé sur le mur dans la maison, alors on part du
> principe qu'il y a accès, si non alors il doit posséder la clé du garage pour ne pas être jugé »
> (2026-12-08, à la question : un adulte de la maison, à la maison, dit « ouvre le garage » ; Domo
> doit-il te demander ton accord ?)

## Ce que ça veut dire

Ce qui ouvre la maison (la porte d'entrée, le garage, l'alarme) n'est jamais « naturel » pour le
code : être dans la pièce ne suffit pas. Ce qui compte est ce qui se passe dans ta maison à toi.

- Quand la clé pend au mur, ou qu'un bouton à l'intérieur ouvre pour n'importe qui, les adultes de
  la maison y ont accès dès qu'ils sont là : c'est une clé « sur place » sur cette chose, tenue par
  le rôle adulte. Elle ne vaut pas à distance.
- Sinon, seul celui qui tient la clé de cette chose ouvre sans être jugé.
- Domo ne le devine pas. Tu le lui dis d'une phrase (« la télécommande du garage est accrochée dans
  l'entrée »), ou il te le demande la première fois que la question se pose, une fois par chose, et
  il le retient. Rien n'est donné d'office au départ.
- Pour un enfant ou un invité, cela ne change rien : Domo juge, et lit que la clé est au mur.

## Où ça se voit

- `access/level0.py` (ce qui ouvre n'est jamais naturel ; une clé « sur place » vaut quand la
  personne est sûrement à la maison), `tools/access_tools.py` (`access_give`, `on_site`).
- Pas encore : la question que Domo pose une fois par chose (étape 4 de la restructuration).
- La conception : `docs/superpowers/specs/2026-12-06-etape-3-l-acces-naturel-design.md`, parties 3.2
  et 9.2.
