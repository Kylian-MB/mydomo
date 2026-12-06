# Après ton premier essai réel : vite, vrai, discret

Décidé le 2026-11-27, complété le 2026-11-28. État : en vigueur.

## Tes mots

> « j'ai remarqué que beaucoup le temps d'attente quand on demande une action a Domo est parfois très
> longue, jusqu'à 1minute, ce qui n'est pas assez rapide, il faut que ce soit presque instantanée. »
> (2026-11-27)

> « Ok, mais pourquoi tu me dit ça, c'est propre a toi, moi je demande juste que ça fonctionne »
> (2026-11-27)

## Ce que ça veut dire

Ton premier essai comme une vraie installation a montré ce qu'aucun test n'avait vu. Ce que tu attends
depuis :

- une action demandée part presque tout de suite ;
- Domo vérifie l'état réel avant de dire « c'est fait » ; une réponse fausse est montrée, puis remplacée
  par la vraie ;
- il n'écrit à quelqu'un que ce qui lui sert, en peu de mots ;
- il retient ce qu'il a déjà essayé, et corrige son outil quand il se trompe ;
- il décide lui-même s'il doit réfléchir avant de répondre ; au départ, il ne réfléchit pas.

Ces retours sont la raison de la restructuration (décision 0022).

## Où ça se voit

- `conversation/done_check.py` : un « c'est fait » vérifié. `conversation/seen.py` : ce que chaque action
  a donné.
- `scripts/turn_bench/` : le banc qui mesure les temps sur une fausse maison.
- Ce qui reste (« seulement ce qui te sert ») : décision 0027.
