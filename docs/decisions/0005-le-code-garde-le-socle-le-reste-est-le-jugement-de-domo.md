# Le code garde le socle, le reste est le jugement de Domo

Décidé le 2026-10-30, redit le 2026-10-31, le 2026-11-02, le 2026-11-03 et le 2026-11-08. État : en
vigueur.

## Tes mots

> « le code brut ne pourra jamais prévoir toutes les limites » (2026-10-31)

## Ce que ça veut dire

- Une précaution qui peut être laissée au jugement de Domo n'est pas figée dans le code.
- Le code garde le socle : qui a le droit, les secrets jamais montrés, la barrière avant chaque action,
  le contenu venu de dehors traité comme une donnée, les limites de dépense.
- Un « non » du code n'a sa place que là. Pas de refus de commodité : changer, combiner, défaire ou
  reprendre une demande a toujours un chemin, et Domo demande des précisions s'il le faut.
- Le contenu des règles t'appartient. Qui peut quoi, et les limites, se changent en le disant à Domo. Un
  droit peut être donné à une seule personne, avec une limite. Les limites ne sont pas une liste prévue
  d'avance.
- Pas de seuil par défaut non plus. Exemple : prévenir à 80 % d'une limite de dépense n'existe que si tu
  le demandes ou si Domo se le donne.
- Devant un problème que personne n'a prévu, c'est à Domo d'imaginer la solution.

## Où ça se voit

- `docs/architecture.md`, partie 3 : le socle.
- `policy/barrier.py`, `policy/decision.py` : ce que le code décide seul.
- `policy/rights_writer.py`, `policy/limits.py`, `tools/rights_tools.py` : les droits et les limites dits
  en mots.
- L'étape 3 de la restructuration refait la forme des droits (décision 0023) sans changer ce partage.
