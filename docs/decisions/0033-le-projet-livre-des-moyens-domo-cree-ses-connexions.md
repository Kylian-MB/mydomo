# Le projet livre des moyens, Domo crée ses connexions

Décidé le 2026-12-06. État : en vigueur ; le début construit à l'étape 2 de la restructuration
(0.18.0), le chantier « Domo crée ses connexions » après ton essai ; les outils partagés entre
installations : plus tard.

Précise : la décision 0025 (« Home Assistant est le premier outil de départ ») et la décision 0029 (les
outils de départ).

## Tes mots

> « J'aimerais changer aussi ce système par rapport à home assistant, home assistant peu être ajouté si
> le propriétaire le souhaite, mais le but étant de "remplacer", si je peu dire, homme assistant par
> domo, au lieu de contrôler la maison via home assistant, on le fait via domo, avec donc une facilité en
> plus, car c'est domo qui crée les outils, et même des applications ou visuelle si il est connecté a des
> écran ou sur les téléphones. » (2026-12-06)

> « Home assistant peu rester si besoins, même si j'aurais aimé donné les outils a domo pour qu'il crée
> lui même son "applications" de connection a homme assistant si le propriétaire lui demander de se
> connecter a home assistant, de même que pour le reste des modules, en gros un propriétaire pourrais
> décidé de soit connecter domo a HA, soit connecter chaque outils à domo sans passer par HA »
> (2026-12-06)

> « Pareil que HA, je pense que le mieux serait de donné les moyens à domo de pouvoir créer ses
> connections et "applications/outils" lui même » (2026-12-06, à la question : les appareils du réseau
> d'abord, ou aussi une clé radio ?)

> « Dans le futur, je suis d'accord et je pense que cela pourrait être intéressant de donné par défaut
> certains outils à domo pour permettre de consommer moins de token, mais je pense que le mieux serait
> de faire de ces outils des sortes de plugin, que chacun peu créer et partager avec d'autre pour que
> leurs domo puisse réutiliser les "outil/applications/plugin" d'un autre » (2026-12-06)

> « Ok, il faudra penser après a créer un dépôt git pour chaque plugin qui sera créé, de plus,
> n'importe quel domo soit pouvoir, avec l'accord de son propriétaire, mettre en ligne un plugin qu'il
> juge utile pour tout le monde, ou que le propriétaire lui demande de mettre en ligne, sur le compte
> git du propriétaire, ou en créant un compte pour le propriétaire si besoins » (2026-12-06)

> « C'est ça, les plugins deviendront donc des outils créé par domo et maintenu par eux aussi, des
> sortes de projet de collaboration entre les domo si les propriétaire le permet » (2026-12-06)

## Ce que ça veut dire

- **La maison se commande par Domo.** Home Assistant n'est plus le passage prévu : c'est un choix. Qui
  installe Domo peut le brancher à Home Assistant, ou brancher chaque appareil à Domo sans passer par
  Home Assistant.
- **Le projet livre des moyens, pas des connexions toutes faites.** Joindre un appareil sur le réseau de
  la maison, trouver ceux qui s'y trouvent, parler leur langage, rester à l'écoute, garder un secret,
  montrer quelque chose. Avec ces moyens, Domo construit lui-même chaque connexion, comme il construit
  ses autres outils : vers Home Assistant si on le lui demande, sinon vers chaque appareil ou chaque
  passerelle. Cela vaut aussi pour une clé radio branchée sur le serveur.
- **Il construit aussi ce qui se voit** : des applications ou des visuels, sur les écrans et les
  téléphones auxquels il est relié.
- **Chaque moyen reste derrière le socle** : les secrets au coffre, les sorties par le gardien et ses
  zones, le code de Domo dans le bac à sable, les plafonds de dépense.
- **Plus tard**, des outils pourront être donnés d'avance pour dépenser moins de tokens, mais comme des
  plugins que chacun peut créer et partager, pour que le Domo de l'un réutilise l'outil ou l'application
  d'un autre. Un plugin venu d'ailleurs est un contenu de dehors : il passe les mêmes contrôles qu'un
  outil que Domo construit (décision 0010).
- **Plus tard aussi, mettre un plugin en ligne.** Chaque plugin a son dépôt git. Domo en publie un
  quand tu le lui demandes, ou de lui-même quand il le juge utile à tout le monde, **avec ton
  accord** : c'est ta règle dite exprès, pas un oui que le code ajoute. Il le met sur ton compte git,
  et t'en crée un s'il le faut. Ce qui part ne contient ni secret, ni rien de personnel, ni rien de ta
  maison.
- **Les plugins sont tenus par les Domo eux-mêmes**, comme des projets auxquels plusieurs Domo
  travaillent ensemble, si leurs propriétaires le permettent. Un Domo peut proposer une correction au
  plugin d'un autre, et reprendre les siennes. Ce qui vient d'un autre Domo reste un contenu de
  dehors, contrôlé comme un outil qu'il construit ; la permission de chaque propriétaire est sa règle
  dite exprès.

Ma lecture, que tu n'as pas dite avec ces mots : l'outil `home` de l'étape 2 reste, comme outil de
départ que Domo peut lire, changer ou remplacer (décision 0029) ; l'étape 2 n'est pas arrêtée ; aucune
autre connexion toute faite n'est livrée.

## L'ordre

> « Après ton essai » (2026-12-06, à la question : où places-tu le gros morceau, c'est-à-dire trouver
> les appareils tout seul, parler à ceux qui passent par MQTT ou par une clé radio, afficher un tableau
> de commande sur une tablette ou un téléphone ?)

- Dès l'étape 2 : Domo sait construire seul la connexion à un appareil du réseau qui parle le langage
  du web, quand on lui donne son adresse. C'est prouvé en deux moitiés à la 0.18.0 : un outil
  d'origine « Domo », sans aucun privilège d'outil livré, lit un faux appareil, le commande, l'écoute
  et se rattrape seul après une coupure (sans modèle) ; et un vrai modèle écrit un tel outil qui passe
  les contrôles du code et la vraie relecture, trois fois sur trois. Une fois lancé, cet outil est
  traité exactement comme `home`.
- Deux limites à cette date : seulement le langage du web (requêtes et écoute WebSocket) ; et un outil
  que Domo écrit tient en 20 000 caractères au départ, quand `home` en fait 35 000.
- Les cinq étapes restent comme prévu, et ton essai vient à leur fin (décision 0022).
- Le chantier « Domo crée ses connexions » vient ensuite, avec ce que ton essai aura montré.

## Où ça se voit

- Ce que Domo sait déjà construire, les moyens qui manquent et ce que ça change à chaque étape :
  `docs/superpowers/specs/2026-12-06-revue-du-plan-domo-cree-ses-connexions.md`.
- Aujourd'hui : `madetools/` (construire un outil), `outward/` et `domo_gatekeeper/out.py` (sortir),
  `domo_gatekeeper/listen.py` (écouter), `world/` (le monde que tout outil peut remplir),
  `packages/domo-sandbox/` (là où son code tourne). La consigne qui lui apprend à écrire un outil :
  `prompts/toolmaking.md`. Les deux preuves : `tests/e2e/test_the_house.py` (la connexion qu'il
  construit lui-même) et `packages/domo-core/tests/eval/test_toolmaking_eval.py`.
- Les écrans et les téléphones : décisions 0013 et 0016.
