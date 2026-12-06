# Le jugement se fait à trois vitesses

Décidé le 2026-12-02. État : en vigueur, à construire (étape 3 de la restructuration).

## Tes mots

> « Regarde aussi si il existe un moyen plus cohérent et plus rapide de construire le système de jugement
> […] » (2026-12-02 ; tu parlais d'un système d'IA très rapide, qui ne répond que par oui ou non)

## Ce que ça veut dire

- Le code d'abord : l'accès naturel, les clés et les verrous répondent oui, non, ou « pas de règle », en
  moins d'une milliseconde.
- Puis un réflexe : un petit modèle à la maison qui ne répond que par oui ou non, en une fraction de
  seconde. Il ne peut dire « fais » que pour ce qui se défait, ne coûte rien et n'est pas à quelqu'un
  d'autre. Il est éteint au départ et apprend des décisions du juge.
- Enfin un seul juge qui réfléchit, pour la zone grise. Trois réponses : faire, demander, ne pas faire. À
  qui demander et quelle preuve : le code le déduit.

Aujourd'hui, six juges ou lecteurs différents se partagent ce travail, et le juge du oui a six réponses.

## Où ça se voit

- Aujourd'hui : `confirmations/judge.py`, `prompts/yes_judge.md`, `policy/decision.py`.
- À construire : `docs/superpowers/specs/2026-12-02-analyse-et-projet-de-restructuration.md`, partie 4.4.
- La conception de l'étape : `docs/superpowers/specs/2026-12-06-etape-3-l-acces-naturel-design.md`, parties 3.2 et 3.4.
