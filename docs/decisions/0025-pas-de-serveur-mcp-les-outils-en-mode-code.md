# Pas de serveur MCP : les outils sont une bibliothèque appelée en « mode code »

Décidé le 2026-12-02. État : en vigueur, construit à l'étape 2 de la restructuration (0.18.0).

Précisée par : la décision 0033 (Home Assistant n'est plus le passage prévu, c'est un choix).

Remplace : le client MCP dans le gardien, proposé le même jour.

## Tes mots

> « Je préfère ne pas utiliser de serveur mcp mais principalement le "mode code" d'anthropique »
> (2026-12-02)

## Ce que ça veut dire

- Domo ne se branche pas à des serveurs MCP. Si un service n'existait un jour que sous cette forme, on
  pourrait en faire un module de la bibliothèque : ce n'est ni construit ni prévu, et ce serait à
  décider avec toi.
- Les outils livrés avec le projet et ceux que Domo se crée ont la même forme et font une seule
  bibliothèque de fonctions.
- Pour s'en servir, Domo écrit un petit programme qui tourne dans le bac à sable et appelle ces
  fonctions. Les longues listes restent dans le programme, elles ne repassent pas par le modèle.
- Home Assistant est le premier outil de départ. Il parle à la maison par le gardien. Depuis le
  2026-12-06, c'est un outil parmi d'autres, que Domo aurait pu construire lui-même avec les mêmes
  moyens (décision 0033).
- Chaque fonction qui agit dit ce qu'elle fait, et passe par la barrière avant de partir.
- Ce qu'un outil lit dehors reste marqué comme venu de dehors.

## Où ça se voit

- Déjà là : `tools/program_run.py`, `madetools/asks.py`, `madetools/means.py`,
  `packages/domo-sandbox/src/domo_sandbox/program_module.py`.
- Construit à la 0.18.0 : `starter_tools/home/`, `madetools/library_index.py`, `tools/library.py`,
  `domo_gatekeeper/listen.py`. La conception :
  `docs/superpowers/specs/2026-12-05-etape-2-la-maison-et-la-bibliotheque-design.md`, parties 3.1 à 3.4.
- Raisons : `docs/superpowers/specs/2026-12-02-analyse-et-projet-de-restructuration.md`, partie 5.2.
