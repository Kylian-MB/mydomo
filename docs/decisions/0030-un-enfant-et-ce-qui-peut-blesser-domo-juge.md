# Un enfant et ce qui peut blesser : Domo juge

Décidé le 2026-12-06, complété le même jour. État : en vigueur, construit à l'étape 3 de la
restructuration (0.19.0).

Précise : la décision 0023 (ce qui est « naturel » pour un enfant). Précisée par : la décision 0034 (la
liste de ce qui peut blesser est à Domo). Remplace : « les protections d'un
enfant quel que soit son rôle », gardées dans le socle par la décision 0018.

## Tes mots

> « Domo juge » (2026-12-06, à la question : un enfant seul dans la cuisine dit « allume le four », que
> fait Domo au départ, avant que tu aies donné la moindre règle ?)

> « Domo juge, un enfant de 16ans pourrais avoir la maturité et la possibilité d'ajouter un appareil au
> système par exemple, ou peu avoir une carte bancaire a ajouter au système » (2026-12-06, à la
> question : les autres protections d'un enfant que le code fixe aujourd'hui, restent-elles ?)

## Ce que ça veut dire

Pour un enfant, ce qui peut blesser ou ouvrir la maison (ce qui chauffe, la porte d'entrée, le garage,
l'alarme) n'est ni permis d'office ni verrouillé d'office. Le code n'a pas de règle, donc Domo décide
avec ce qu'il sait : l'âge de l'enfant, un adulte à côté, l'heure.

Tu avais deux autres choix, que tu n'as pas pris : des verrous posés au départ dans le rôle « enfant »,
ou faire tout de suite ce que l'enfant pourrait faire de ses mains.

Un parent peut poser un verrou (« pas le four sans moi ») ou donner une clé (« elle peut ouvrir le
garage ») : Domo ne juge alors plus, il suit.

Cela vaut pour tout le reste. Aucune protection propre à un enfant ne reste figée dans le code : ni
« un adulte doit être d'accord », ni « réservé aux adultes ». Ce qui tient pour un enfant est le socle qui
tient pour tout le monde : les secrets, les limites de dépense, les preuves, les droits qu'on ne lui a
pas donnés, tes règles et tes verrous. « Enfant » reste un fait que Domo connaît, avec l'âge quand il le
sait, et qu'il pèse : un enfant de seize ans n'est pas un enfant de six ans.

## Où ça se voit

- `access/level0.py` (`_natural_thing` : pour un enfant, ce qui peut blesser ou ouvrir n'a pas de
  règle), `access/judge.py`.
- La conception : `docs/superpowers/specs/2026-12-06-etape-3-l-acces-naturel-design.md`, parties 3.2 et
  3.8.
- La règle dont elle découle : décision 0005 (le code garde le socle, le reste est le jugement de Domo).
