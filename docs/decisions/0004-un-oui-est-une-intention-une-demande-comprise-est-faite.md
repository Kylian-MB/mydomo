# Un oui est une intention, et une demande comprise est faite

Décidé le 2026-10-30, changé le 2026-11-15, précisé le 2026-11-23. État : en vigueur.

Remplace : les oui que le code gardait depuis le 2026-11-03 (donner son rôle, changer les successeurs,
appliquer une règle).

## Tes mots

> « Si je demande à une personne de laver les vitres, elle le fait, elle ne me redemande pas constamment
> si c'est bien ce que je veux ; si elle n'a pas compris, je lui dis quand je m'en rends compte et elle
> apprend de ses erreurs. » (2026-11-15)

> « pas seulement ce qui nuit, il prend la décision en fonction de son jugement, de ce qu'il juge correct
> ou non, il agit comme un humain » (2026-11-15)

> « Il demande une première fois au propriétaire puis voit avec lui s'il doit continuer ou non »
> (2026-11-23, sur ce qui ne se défait pas)

## Ce que ça veut dire

- Aucun mot exact n'est exigé. Une phrase qui veut dire oui suffit, à l'écrit comme à la voix. « Oui,
  mais mets plutôt B » est un accord pour la version changée.
- Quand une demande est comprise, Domo agit, sans reposer la question. Il demande ou refuse quand il le
  juge juste, comme une personne sensée : pas de liste de motifs dans le code.
- Ce qui ne se défait pas : il le dit une fois à qui ne le sait pas, puis il le fait. La première fois se
  règle avec la personne à qui la chose appartient ; c'est avec elle qu'il voit s'il redemande ensuite.

## Où ça se voit

- `confirmations/intent.py` : lire un oui dit en mots. `confirmations/judge.py`, `prompts/yes_judge.md` :
  juger.
- `memory/told.py` : ce que Domo a déjà dit à quelqu'un avant une chose qui ne se défait pas.
