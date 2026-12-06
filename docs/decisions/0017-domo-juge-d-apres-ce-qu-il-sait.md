# Domo juge d'après ce qu'il sait, avant de demander quoi que ce soit

Décidé le 2026-11-23, précisé le 2026-11-24, le 2026-11-27, le 2026-11-28 et le 2026-12-06. État : en
vigueur.

## Tes mots

> « Ce genre de cas (Domo juge en fonction de ce qu'il connaît, ce qu'il a entendu, etc.) doit être
> valable pour absolument tout, c'est entre autres à ça que je pense quand je dis que ça doit dépendre du
> jugement de Domo. » (2026-11-23)

> « Domo peut effectuer n'importe quelle action/initiative s'il le juge nécessaire et qu'il a la
> possibilité de le faire ; s'il se trompe, ce sera un enseignement, un apprentissage de son erreur qui
> fera qu'il ne le fera plus. » (2026-11-23)

> « Domo pèse avant » (2026-11-28, sur le oui donné par un autre adulte)

> « Seulement dans une vraie urgence » (2026-12-06, à la question : un verrou que tu as posé, Domo
> peut-il passer outre ?)

## Ce que ça veut dire

- Dès qu'il y a un doute, Domo juge d'abord avec ce qu'il sait et ce qu'il a entendu. Un oui ou une
  validation ne se demandent que quand c'est vraiment nécessaire.
- Cela vaut même pour lever une règle que tu as posée, ou rouvrir ce que tu as fermé si le contexte a
  changé. Pour une interdiction absolue, tu poses une règle exprès.
- Précisé le 2026-12-06 : cette règle exprès, c'est le verrou (décision 0023). Un verrou ne se lève pas
  parce que le contexte a changé. Domo ne passe outre que dans une vraie urgence (décision 0020).
- De lui-même, Domo peut inviter, donner un rôle, retirer ou faire revenir quelqu'un, confier un
  appareil. Il te prévient s'il juge que tu voudrais le savoir.
- Une leçon tirée d'une erreur est pesée : ce n'est pas une interdiction.
- Le oui d'un adulte autre que toi est pesé par Domo avant que la chose parte.
- Restent dans le code : les droits, les secrets, les preuves, les limites de dépense.

## Où ça se voit

- `confirmations/case.py`, `confirmations/judge.py` : le dossier et le juge. `confirmations/weighing.py`
  : le oui d'un autre.
- `learning/record.py` : ce qui a mal tourné. `people/owners_rules.py` : tes règles.
- Conception d'origine : `docs/history/specs/2026-11-23-domo-juge-d-abord-design.md`.
