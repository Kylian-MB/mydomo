# Domo donne des accès par des rôles

Décidé le 2026-11-24. État : en vigueur ; gardé à l'étape 3 de la restructuration. Page écrite après coup,
le 2026-12-06.

## Tes mots

> « Non, c'est ok » (2026-11-24, à la question « veux-tu en changer un ? », devant la liste des choix du
> plan de « Domo crée les personnes »)

## Ce que ça veut dire

Ce sont des choix du plan que tu as acceptés d'un mot, pas une phrase de toi. Ceux qui touchent les
accès :

- Domo donne un accès à quelqu'un **par un rôle**, jamais par un droit posé sur la personne. Un rôle pour
  une seule personne est possible.
- Les droits donnés directement à une personne restent à toi.
- Inviter n'est dans aucun rôle : un adulte le demande, Domo juge, et invite en son nom.
- Un rôle que Domo a créé et que plus personne ne porte est retiré, après sept jours s'il n'a jamais
  servi.

À l'étape 3, « droit » devient « clé » : toi seul donnes une clé directe sur ce qui est à la maison,
chacun sur ce qui est à lui, et Domo passe par les rôles. Le ménage des rôles ne touche ni un rôle de
départ ni un rôle préparé pour quelqu'un d'attendu.

## Où ça se voit

- `tools/role_tools.py`, `people/` (les rôles créés), `tools/access_tools.py` et `access/grants.py`
  (qui peut donner une clé ou poser un verrou : l'assistant, par des rôles seulement).
- `docs/superpowers/specs/2026-12-06-etape-3-l-acces-naturel-design.md`, partie 3.5.
- Les décisions voisines : 0018 (Domo crée les rôles), 0023 (clés, verrous, rôles).
