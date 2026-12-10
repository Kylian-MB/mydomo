# Les droits partent de ce que la personne peut déjà faire de ses mains

Décidé le 2026-12-02, précisé le 2026-12-06. État : en vigueur, construit à l'étape 3 de la
restructuration (0.19.0).

Précisée par : la décision 0030 (ce qui est « naturel » pour un enfant) et la décision 0035 (ce qui
ouvre la maison).

## Tes mots

> « une personne se trouvant dans la maison aurais accès aux interrupteur sur le mur, donc pourquoi ne
> pourrait-il pas les contrôler via ce système » (2026-12-02)

> « Oui sur ce principe, mais en gardant un système de rôle (peut-être modifié) afin de permettre
> quand-même d'ajouter ou de retirer des accès, même disponible physiquement pour la personne, facilement
> » (2026-12-02)

> « Seulement dans une vraie urgence » (2026-12-06, à la question : un verrou que tu as posé, Domo
> peut-il passer outre ?)

## Ce que ça veut dire

Ce qu'une personne peut faire de ses mains, là où elle est, avec ce qu'elle a, Domo le fait pour elle
tout de suite, sans juge ni oui. Trois couches seulement :

- l'accès naturel : là où elle est (dans une pièce, ce qui s'y commande au mur), ce qu'elle a (la clé de
  la maison ouvre la porte d'entrée), ce qui est à elle ;
- les clés : ce qu'on lui donne en plus, parfois avec une fin (« jusqu'à dimanche ») ;
- les verrous : ce que toi ou un parent interdisez, comme une sécurité enfant. Un verrou passe avant tout
  le reste. Une seule exception : une vraie urgence, un danger réel pour quelqu'un (décision 0020). Un
  contexte qui a changé ne suffit pas (décision 0017).

Les rôles restent, sous une autre forme : un rôle est un ensemble de clés et de verrous qui porte un nom
(« enfant », « ami », « voisin »). On le pose sur une personne ou on le retire d'un coup. Toi ou Domo
pouvez en créer.

## Où ça se voit

- `access/level0.py` (le socle, les verrous, l'accès naturel, les clés), `access/question.py` (où est
  la personne, les choses visées), `access/marks.py`, `access/grants.py`, `access/bundles.py`.
- L'analyse : `docs/superpowers/specs/2026-12-02-analyse-et-projet-de-restructuration.md`, parties 4.1
  à 4.3.
- La conception de l'étape : `docs/superpowers/specs/2026-12-06-etape-3-l-acces-naturel-design.md`,
  parties 3.2, 3.3, 3.5 et 3.7.
- Comment Domo donne un accès : décision 0031.
