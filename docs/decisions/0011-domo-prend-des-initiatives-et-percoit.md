# Domo prend des initiatives et perçoit sans qu'on lui parle

Décidé le 2026-11-03, précisé le 2026-11-08 et le 2026-11-16. État : en vigueur ; percevoir la maison :
construit à l'étape 2 de la restructuration (0.18.0) ; micros des pièces et caméras : plus tard.

## Ce que ça veut dire

- Domo tourne en permanence. Il apprend les habitudes de la maison et de chacun avec tout ce à quoi il a
  accès, et il agit sans qu'on lui demande : éteindre quand on quitte une pièce, couper la télé quand on
  va dormir, baisser le son quand on parle.
- S'il a des micros ou des caméras, il écoute et voit tout le temps. Les personnes en sont prévenues.
- Il décide s'il dit ce qu'il a fait. Chacun peut le régler (« dis-le-moi quand tu ajoutes quelque chose
  à mon agenda »).
- Tu peux lui demander de se couper un moment. Il en juge : il peut refuser, même sans le dire, si la
  demande est déplacée ou faite sous la menace.
- Il se met en pause seul quand rien ne se passe, et choisit ce qui le réveille : une date, un événement,
  un son, un script à lui.
- Quand il parle le premier, il choisit où selon ses moyens : dans la maison, là où est la personne, ou
  par un message.
- Si tu le décides, il crée ou réactive seul le profil d'un ami qui vient, et retire les accès d'un
  invité mis à la porte.

## Où ça se voit

- `upkeep.py`, `conversation/starts.py`, `plans/` : la boucle de fond et ses réveils.
- `madetools/triggers.py` : ce qui lance un outil sans lui.
- Étape 2 : `docs/superpowers/specs/2026-12-05-etape-2-la-maison-et-la-bibliotheque-design.md`, parties
  3.4 et 3.5.
