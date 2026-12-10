# La liste de ce qui peut blesser est à Domo

Décidé le 2026-12-08. État : en vigueur, construit à l'étape 3 de la restructuration (0.19.0).

Précise : la décision 0030 (ce qui peut blesser ou ouvrir se juge) et la décision 0005 (le code garde
le socle, le reste est le jugement de Domo).

## Tes mots

> « Pour ce qui est de ce qui peu blessé, il y a énormément de possibilité, comme par exemple une
> armoire avec serrure automatique qui possède des objets coupant, ou autre, ce serait bien que domo
> puisse rajoute des choses dans cette liste » (2026-12-08, à propos de la liste de ce qui peut
> blesser, alors écrite dans le code)

## Ce que ça veut dire

Le code ne peut pas connaître tout ce qui blesse dans une maison. Il donne un départ (le four, un
radiateur d'appoint, le chauffe-eau ; la serrure, la porte de garage, l'alarme), et Domo fait le
reste.

- **Ajouter est libre.** Domo marque une chose « peut blesser » ou « peut ouvrir » dès qu'il
  l'apprend : par son nom, par sa pièce, par ce qu'on lui dit (« attention, les couteaux sont là »).
  Il n'attend ni un oui ni le juge. Le pire qu'une marque de trop coûte est une question de plus, et
  elle se retire d'une phrase.
- **Un genre entier.** Il peut marquer tout un genre de chose (« tout ce qui est une trancheuse ») :
  la marque vaut pour les choses déjà là et pour celles qui arriveront.
- **Pourquoi.** Avec la marque, il garde quelques mots (« garde les couteaux ») que le juge lit : une
  armoire à couteaux n'est pas pesée comme un four. Des mots que personne de la maison n'a dits ne
  sont écrits que si le juge les a lus.
- **Retirer donne un droit.** Rendre une chose moins dangereuse se décide comme un droit : fait tout
  de suite quand tu le demandes, jugé sinon, jamais écrit quand le juge se tait. Un genre de la liste
  de départ ne se relâche que chose par chose.
- Un outil ne pose aucune marque : il dit un genre, rien d'autre.

## Où ça se voit

- `access/marks.py` (le départ par genre), `world/` (la marque d'une chose, celle d'un genre, les
  mots de pourquoi), `tools/world_tools.py` (`world_set` : ajouter est libre, relâcher est jugé).
- La conception : `docs/superpowers/specs/2026-12-06-etape-3-l-acces-naturel-design.md`, parties 3.7
  et 9.1.
