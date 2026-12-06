# Tu donnes le fournisseur et la clé, Domo choisit le modèle

Décidé le 2026-10-31, redit le 2026-11-03, précisé le 2026-11-08, le 2026-11-09, le 2026-11-16 et le
2026-11-24. État : en vigueur.

## Tes mots

> « ça doit marcher sur tous les PC ou serveurs […] » (2026-11-24, sur les modèles de parole)

## Ce que ça veut dire

- On ne te demande jamais de choisir un modèle. Domo prend le meilleur pour chaque tâche, selon le budget
  et la puissance qu'il faut.
- Le budget vient de ce que tu dis : une somme, « économise », ou rien. Sans consigne, Domo comprend seul
  ou te demande. C'est lui qui décide comment économiser.
- Tu peux donner plusieurs clés, plusieurs fournisseurs, ou un modèle local en plus.
- Par défaut Domo gère pour tout le monde. Tu peux décider que chacun donne sa clé ou son budget.
- Un invité se sert de la clé générale si la personne qui l'invite s'en sert aussi. Domo te prévient ou
  non, à son choix ; tu peux changer la règle ou limiter les invités.
- Quand quelqu'un réclame un modèle précis, Domo juge si c'est une bonne idée.
- Le modèle local et les modèles de parole sont aussi son choix, d'après la machine où il tourne. Rien ne
  dépend d'une machine en particulier.

## Où ça se voit

- `llm/picker.py`, `llm/router.py`, `llm/tasks.py` : le choix par tâche.
- `llm/spending.py`, `llm/metered.py` : les limites de dépense, tenues par le code.
- `llm/person_picker.py`, `tools/keys_house.py` : les clés de chacun et la clé générale.
- `packages/domo-speech/src/domo_speech/measure.py` : la mesure de la machine pour la parole.
