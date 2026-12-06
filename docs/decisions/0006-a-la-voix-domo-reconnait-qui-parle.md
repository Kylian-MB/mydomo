# À la voix, Domo reconnaît qui parle et agit avec ses droits

Décidé le 2026-10-31, précisé le 2026-11-12, le 2026-11-23, le 2026-11-24 et le 2026-11-27. État : en
vigueur.

## Tes mots

> « oui, n'oublie pas aussi que tous les micros n'ont pas la même voix qui y passe, c'est pourquoi
> l'intonation et la manière de parler devront aussi être un moyen de reconnaître une personne »
> (2026-11-23)

> « […] le but est de déranger le moins possible la personne avec des vérifications, celles-ci sont à
> faire s'il y a un vrai doute » (2026-11-24)

## Ce que ça veut dire

- Une voix reconnue suffit. Domo s'appuie sur plusieurs indices : le son de la voix (appris micro par
  micro), la manière de parler, la page où la personne est connectée. Un indice pèse pour ou contre.
- Une voix change (un enfant grandit, un rhume) : Domo s'y adapte et juge sur les autres indices.
- Pas de liste fermée de preuves : une phrase secrète, le téléphone, ou un moyen que Domo invente et que
  la personne accepte. Domo a le dernier mot : un mot de passe juste ne suffit pas si le reste ne colle
  pas.
- Il ne doit pas être trop prudent. L'ordinaire se fait même s'il est moins sûr. Un geste physique sans
  risque passe avec moins de certitude ; déverrouiller la porte se juge. Pour le sensible, il ne demande
  une preuve que s'il a un vrai doute.
- Aucun son n'est gardé : seulement le texte qu'il juge utile et des empreintes de voix.

## Où ça se voit

- `channels/voice/whose.py`, `channels/voice/prints.py`, `prompts/whose_voice.md` : qui parle.
- `identity/clues.py` : les indices. `proofs/` : les preuves, vérifiées par le code.
- `packages/domo-speech/` : le service de parole, qui ne garde rien.
- Étape 3 : pour un geste de la maison, la pièce d'où vient la voix suffit le plus souvent ; savoir qui
  parle compte pour ce qui est personnel ou demande une clé. « Déverrouiller la porte se juge » devient :
  un verrou ou une clé d'abord, le jugement sinon (décision 0023).
