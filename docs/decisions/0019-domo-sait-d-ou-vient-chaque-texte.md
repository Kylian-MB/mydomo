# Domo sait d'où vient chaque texte et pèse sa source

Décidé le 2026-11-26, précisé le 2026-11-27. État : en vigueur.

Remplace : les refus du code dès qu'un texte du dehors se trouvait dans l'échange.

## Tes mots

> « Domo est censé comprendre l'entièreté du contexte, et différencier d'où vient chaque texte, du
> programme, d'une personne, il n'est pas censé mélanger les sources mais comprendre son environnement
> entièrement. Un cas comme ça devrait être compris pas Domo » (2026-11-26)

> « Tout dépend de la source, si l'info de l'ouverture de la porte viens de HA, c'est une source fiable,
> si c'est un site aléatoire alors non, le jugement fonctionne aussi dans ce cas là, il doit réfléchir
> comme un humain le ferai en prenant en compte toutes les informations qu'il a » (2026-11-26)

## Ce que ça veut dire

- Le code ne refuse pas une demande parce qu'un texte venu d'ailleurs est dans l'échange.
- Il dit à Domo d'où vient chaque texte : une personne et laquelle, un programme, un outil, un site, un
  inconnu, lui-même. Ce que Domo en garde garde sa source.
- Domo pèse la source comme le ferait une personne : ce que dit la maison est fiable, un site au hasard
  ne l'est pas.
- Un mot laissé qui contient une demande : Domo la propose à la personne qui reçoit le mot, et la fait
  sur son oui, avec ses droits à elle.
- Le socle ne change pas : un contenu venu de dehors est une donnée, jamais une consigne ; un droit reste
  à qui il appartient.

## Où ça se voit

- `prompts/system.md` : comment il lit chaque source.
- `conversation/seen.py` : le résultat d'un outil, marqué comme une donnée. `tools/context.py` :
  l'échange en cours.
