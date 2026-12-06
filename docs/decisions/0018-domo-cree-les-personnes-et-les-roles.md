# Domo crée lui-même les personnes et les rôles

Décidé le 2026-11-23, précisé le 2026-11-27, changé le 2026-12-06 (les protections d'un enfant). État :
en vigueur ; ce qu'il entendra par les micros des pièces : plus tard.

## Tes mots

> « […] il y aura le moins de demandes humaines possible pour des choses qui pourraient être gérées par
> Domo. » (2026-11-23)

> « un accès n'a pas forcément de connexion avec la page web ou autre, un accès est la capacité
> d'utiliser Domo » (2026-11-23)

> « Les rôles peuvent-ils être créés par Domo lui-même si besoin, par exemple un rôle meilleur ami, ami,
> voisin, ou autre ; il créera les rôles s'il en a besoin. » (2026-11-23)

## Ce que ça veut dire

- Ce n'est plus à une personne de créer les utilisateurs. Domo fait une fiche pour qui vit ici, vient ou
  va venir, d'après ce qu'il sait, lit et entend.
- Un accès n'est pas un compte : on peut dire à Domo que quelqu'un a accès sans qu'il ait de mot de
  passe.
- Domo crée les rôles dont il a besoin, avec leurs accès de départ, sauf ce qui n'appartient qu'à toi.
- Tu peux lui dire de ne plus créer ni retenir de nouvelles personnes, d'accepter ou de refuser
  quelqu'un, de retirer des accès. Lui demander de créer un accès à la main reste possible.
- « Oublie-moi » marche sans ton oui. Une règle que tu as écrite sur la personne reste, avec son nom.
- Socle : un seul propriétaire, tes consignes avant tout jugement, un programme ne crée jamais de
  personne.
- Jusqu'au 2026-12-06, le socle gardait aussi « les protections d'un enfant quel que soit son rôle ».
  Ce n'est plus le cas : aucune protection propre à un enfant ne reste figée dans le code, Domo juge
  (décision 0030). Le code d'aujourd'hui les porte encore ; l'étape 3 les retire.

## Où ça se voit

- `people/` (fiches, réunir, oublier, tes consignes, rôles créés), `tools/people_tools.py`,
  `tools/role_tools.py`.
- Étape 3 : un rôle devient un ensemble de clés et de verrous (décision 0023). Domo donne des accès par
  des rôles (décision 0031).
