# Le jugement se fait à trois vitesses

Décidé le 2026-12-02, précisé le 2026-12-06. État : en vigueur ; le code et le juge : construits à
l'étape 3 de la restructuration (0.19.0) ; le réflexe : à construire (étape 4).

## Tes mots

> « Regarde aussi si il existe un moyen plus cohérent et plus rapide de construire le système de jugement
> […] » (2026-12-02 ; tu parlais d'un système d'IA très rapide, qui ne répond que par oui ou non)

> « Il fait si ça se défait, sinon il demande » (2026-12-06, à la question : le juge ne répond pas en
> trois secondes, que fait Domo ?)

## Ce que ça veut dire

- Le code d'abord : l'accès naturel, les clés et les verrous répondent oui, non, ou « pas de règle », en
  moins d'une milliseconde.
- Puis un réflexe : un petit modèle à la maison qui ne répond que par oui ou non, en une fraction de
  seconde. Il ne peut dire « fais » que pour ce qui se défait, ne coûte rien et n'est pas à quelqu'un
  d'autre. Il est éteint au départ et apprend des décisions du juge. Sa place est préparée à l'étape 3,
  il est allumé à l'étape 4.
- Enfin un seul juge qui réfléchit, pour la zone grise. Trois réponses : faire, demander, ne pas faire. À
  qui demander et quelle preuve : le code le déduit.
- Si le juge ne répond pas à temps : ce qui se défait, ne coûte rien et n'est pas à quelqu'un d'autre
  part tout de suite ; pour le reste, Domo demande. À partir de l'étape 3, cela remplace la règle du
  2026-11-15 (une demande de la personne, restée sans réponse du juge, était faite).

Aujourd'hui, six juges ou lecteurs différents se partagent ce travail, et le juge du oui a six réponses.

## Où ça se voit

- `access/level0.py` (le code), `access/judge.py` et `prompts/judge.md` (le juge, et ce qui décide
  quand il se tait), `access/decide.py` (l'entrée unique), la table `access_verdicts` (les exemples du
  réflexe).
- L'analyse : `docs/superpowers/specs/2026-12-02-analyse-et-projet-de-restructuration.md`, partie 4.4.
- La conception de l'étape : `docs/superpowers/specs/2026-12-06-etape-3-l-acces-naturel-design.md`, parties 3.2 et 3.4.
