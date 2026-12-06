# Domo gère sa mémoire et juge qui croire

Décidé le 2026-11-03, précisé le 2026-11-15 et le 2026-11-16. État : en vigueur.

## Tes mots

> « […] fera forcément des erreurs, comme supprimer quelque chose trop tôt, c'est ce qui lui permettra
> d'apprendre et de s'adapter aux attentes de chacun. » (2026-11-03)

> « pour le secret ça peut aussi être de son jugement » (2026-11-15)

## Ce que ça veut dire

- Domo garde et supprime selon son jugement, enregistrements compris.
- Tout le monde peut ajouter à sa mémoire, enfants et invités aussi. Il juge si c'est vrai et s'il le
  retient. Il sait qui l'a dit, et si c'est confirmé.
- Qui croire s'apprend : la parole d'une mère sur l'allergie de son enfant pèse plus que celle d'un
  invité. Il n'y a pas de règle « toujours vérifier ».
- Une confiance par personne : Domo note des faits (ce qui a été dit s'est révélé vrai, faux par erreur,
  ou faux en le sachant) et le code en tire un pourcentage. Il pèse dans son jugement, ce n'est jamais
  une règle. Chacun peut demander le sien et ses raisons.
- Un secret n'est pas mis de lui-même sous ses yeux dans le tour de quelqu'un d'autre. Domo peut aller le
  chercher ou le lever s'il le juge nécessaire.
- Un code ou un mot de passe à retenir, c'est ton choix : Domo te dit les risques, et cherche un moyen
  sûr si tu le demandes. Aujourd'hui sa mémoire refuse encore ce qui a la forme d'un secret ; le moyen
  sûr est le coffre.

## Où ça se voit

- `memory/service.py`, `memory/review.py` : retenir, relire, oublier. `trust/score.py` : la confiance.
- `domo_gatekeeper/vault.py` : le coffre, où un secret se désigne sans être vu.
