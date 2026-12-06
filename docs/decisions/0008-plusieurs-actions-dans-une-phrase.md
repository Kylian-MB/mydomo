# Plusieurs actions dans une phrase sont toutes faites, dans l'ordre

Décidé le 2026-11-01, complété le 2026-11-02. État : en vigueur.

## Ce que ça veut dire

Tu dis en une phrase que tu pars, que ton accès va à quelqu'un d'autre et qu'on te retire du système :
les trois choses sont faites, dans cet ordre.

- Les étapes gardent les droits que la personne avait au moment de sa demande, pour ce que la suite
  elle-même lui retire. Ce que quelqu'un d'autre change entre-temps s'applique.
- Chaque étape passe par la barrière, comme toute action.
- À un échec, c'est Domo qui décide du mieux : continuer, abandonner ou défaire.
- Une suite qui attend peut être changée, comme n'importe quelle demande.
- Après un oui ou un non, Domo l'apprend tout de suite et juge s'il répond. Il peut se taire.

## Où ça se voit

- `confirmations/chain.py`, `confirmations/steps.py` : la suite et ses étapes.
- `confirmations/replan.py` : changer une suite qui attend. `tools/chain.py` : l'outil de Domo.
- Conception d'origine : `docs/history/specs/2026-11-01-actions-enchainees-depart-design.md`.
