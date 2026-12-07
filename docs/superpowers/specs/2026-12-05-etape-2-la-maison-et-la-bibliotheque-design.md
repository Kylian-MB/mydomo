# Étape 2 : la maison et la bibliothèque — conception courte

Date : 2026-12-05. Deuxième des cinq étapes de la restructuration
(`2026-12-02-analyse-et-projet-de-restructuration.md`). Taille : grande. Elle part de `main` après la
fusion de la 0.17.0. Version visée : 0.18.0. Branche proposée : `feat/the-house-and-the-library`.

« Mon choix » marque ce que j'ai tranché sans toi ; la liste est en partie 6.

## 1. Ce qui change pour toi

- **Tu dis « connecte Home Assistant », et la maison est là.** Domo demande l'adresse, la clé part au
  coffre sans passer par lui, et il découvre seul les pièces, les appareils et leur état. Plus besoin
  qu'il se construise d'abord un outil (celui de ton essai a raté sa construction 11 fois).
- **Domo sait où sont les choses et, peu à peu, où sont les gens.** « La lumière du bureau » est une
  chose rangée dans une pièce, plus un relais sans nom retrouvé à tâtons. Il sait qu'il y a quelqu'un
  dans le salon, que tu viens de rentrer, qu'une porte s'est ouverte.
- **Il perçoit sans qu'on lui parle.** Ce que Home Assistant signale lui arrive en continu, sans appel à
  un modèle. Ses outils peuvent réagir (« quand l'alarme est mise, éteins tout ») sans le réveiller.
- **Un geste rend l'état réel.** Après « éteins la terrasse », l'outil relit la terrasse : Domo sait si
  c'est vraiment éteint avant de te répondre.
- **Les demandes sur beaucoup d'appareils se font en un seul passage** : Domo écrit un petit programme
  (lire, choisir, agir, vérifier) au lieu de plusieurs allers-retours avec le modèle.

Rien ne change encore dans les droits (étape 3) ni dans le déroulé d'un tour (étape 4).

## 2. Ce qui existe déjà et qu'on réutilise

Le « mode code » est en grande partie là, sous un autre nom :

- `program_run` lance un programme écrit par Domo dans le bac à sable, et ce programme peut déjà
  rappeler le cœur en cours de route par le module `domo` : `domo.tool` (appeler un de ses outils),
  `domo.out` (sortir par le gardien, secret injecté par référence), `domo.read`/`write` (sa base),
  `domo.wake` (le réveiller), `domo.later`.
- Un outil de Domo (`MadeTool`) déclare ses opérations et leurs risques ; chaque appel passe par la
  barrière ; un gros résultat est mis de côté (`conversation/shelf.py`).
- Des déclencheurs lancent un outil sans modèle (`MadeToolTrigger` : heure, arrivée, retour).
- Le gardien sort vers la maison par adresse ouverte et par zone (`out.py`), réponse nettoyée des secrets.
- Le banc de mesure a déjà une fausse maison de 1 800 choses (`scripts/turn_bench`).

Ce qui manque : des outils livrés avec le projet, une connexion qui reste ouverte pour écouter, la
notion de pièce, de chose et de présence, et une façon pour Domo de trouver un outil sans les porter
tous à chaque appel.

## 3. Ce qui est construit

### 3.1 La bibliothèque

- Tous les outils (ceux du projet et ceux de Domo) forment une bibliothèque. Le contexte du tour n'en
  porte que l'**index** : un nom et une ligne par outil. Domo lit la fiche d'un outil (ses opérations,
  leurs arguments, un exemple) avec `library_look` quand il en a besoin.
- Dans un programme, il les appelle par `domo.tool("home.act", {...})`, comme aujourd'hui.
- **Un mélange des deux** (ta réponse du 2026-12-05 : « n'y a-t-il pas moyen de faire un mélange des
  deux ? Je te laisse décider, le but étant qu'il soit le plus rapide possible tout en consommant le
  moins de tokens possible ») :
  - un geste simple est un **appel direct** : c'est le plus rapide, et il ne coûte que la fiche de
    l'outil. « Allume le salon » ;
  - dès qu'il faut lire puis choisir puis agir, c'est un **programme** : un seul passage par le modèle au
    lieu de trois, et les listes restent dans le bac à sable. « Éteins tout sauf la chambre » ;
  - les outils proposés en appel direct sont peu nombreux (huit au plus) et c'est Domo qui les choisit,
    d'après ce qu'il utilise ; le reste de la bibliothèque ne pèse qu'une ligne par outil ;
  - **un programme qui a marché se garde** (`from_run`, déjà là) : la fois suivante, c'est un appel
    direct, sans réécrire le programme ;
  - le code note pour chaque demande le temps et les tokens de la voie prise, pour que Domo apprenne
    laquelle est la meilleure chez toi.
- À mesurer avant de promettre : le temps de départ d'un programme dans le bac à sable (visé : moins de
  300 ms ; sinon, garder un processus prêt d'avance).

### 3.2 Les outils de départ

- Un outil de départ est un dossier du dépôt (`packages/domo-core/src/domo_core/starter_tools/<nom>/` :
  code, opérations et risques, arguments, exemples). Au démarrage, le cœur le range comme un
  `MadeTool` d'origine `starter`, après les mêmes contrôles que pour un outil de Domo, sauf la relecture
  par un modèle (le projet l'a déjà relu).
- Il n'est **pas actif** tant que personne n'a rien branché : à l'installation, aucun outil n'est
  connecté. Domo voit dans son index qu'il « sait se brancher à Home Assistant ».
- Domo peut le lire, le changer, le remplacer. Ta réponse du 2026-12-05 : s'il l'a changé et que le projet en livre
  une version plus récente, il garde la sienne ; il est prévenu qu'une nouvelle existe et juge s'il la
  reprend.

### 3.3 Home Assistant, premier outil de départ

Un outil `home`, écrit en Python pour le bac à sable, qui parle à l'API de Home Assistant par
`domo.out` (adresse ouverte dans la zone « maison », jeton d'accès au coffre) :

| Opération | Ce qu'elle fait | Risque déclaré |
|---|---|---|
| `look` | état de choses, filtré à la source (par pièce, par genre, « ce qui est allumé ») | aucun |
| `act` | un geste sur une ou plusieurs choses d'un coup, puis relit et rend `voulu` / `obtenu` par chose | physique |
| `sync` | lit les pièces, les appareils et les entités, et met le monde à jour (3.5) | aucun |
| `heard` | reçoit un lot d'événements (3.4) et met le monde à jour ; peut réveiller Domo | aucun |

Le branchement se fait dans la conversation, à l'écrit ou à la voix : l'adresse est dite à Domo, le
jeton est saisi dans le champ du coffre (chemin déjà en place), puis Domo lance `sync` et ouvre l'écoute.

### 3.4 Écouter : une connexion qui reste ouverte

Le cœur n'a pas de réseau et le bac à sable non plus : seule une pièce du gardien peut tenir la connexion.

- Le gardien gagne une **écoute** : une connexion WebSocket vers une adresse ouverte, avec un court
  script d'ouverture donné par l'outil (les messages à envoyer, le secret désigné par sa référence et
  injecté par le gardien). Il ne sait rien de Home Assistant.
- Les événements reçus sont nettoyés des secrets, bornés en taille et en nombre par seconde, et
  attendus par le cœur (même forme que `/runs/{id}/next` du bac à sable). Le gardien rouvre seul une
  connexion tombée ; le cœur relance alors l'opération que l'outil a nommée pour se remettre à
  jour en demandant l'écoute (`catch_up` : `sync` pour `home`), aucune s'il n'en a nommé aucune.
- Dans le cœur, un nouveau genre de déclencheur, `event` : les événements sont remis par lots (une
  seconde au plus) à l'opération de l'outil qui écoute (`heard`), **sans appel à un modèle**. Les outils
  de Domo peuvent s'abonner de la même façon (« quand l'alarme est mise »).
- Un lot ne réveille Domo que si l'outil le décide (`domo.wake`, déjà plafonné par jour).

### 3.5 Le monde : pièces, choses, présence

Un module `world/` et trois tables :

- **Les pièces** (`places`) : un nom, une pièce parente (étage, maison, jardin), d'où elle vient.
- **Les choses** (`things`) : un nom, sa pièce, son genre (lumière, prise, porte, capteur…), à qui elle
  est (une personne, ou la maison), l'outil et l'identifiant qui la commandent, ce qu'on peut lui faire,
  son dernier état connu et son âge.
- **La présence** (`presence`) : qui (une personne, ou « quelqu'un »), où, d'après quoi (Home Assistant,
  un micro, ce qu'on a dit à Domo), à quel point c'est sûr, depuis quand.

Règles :

- Home Assistant est une **source**, pas la vérité. Domo renomme, déplace, réunit, dit à qui est une
  chose (`world_look`, `world_set`), et ses corrections survivent à un nouveau `sync`.
- Un outil met le monde à jour par une nouvelle fonction du programme, `domo.world(...)`, bornée par le
  code : un outil ne touche que les choses qu'il commande.
- Un micro a une pièce : Domo l'apprend (« ce micro est dans le salon ») et `Moment.place`, jamais rempli
  aujourd'hui, l'est enfin.
- Une opération qui agit déclare l'argument qui porte ses cibles. Le journal, les leçons et le juge
  parlent alors de **la chose** (`thing:<id>`) et plus de l'outil (`tool:<nom>`) : « la lumière du bureau
  a déjà raté deux fois » devient possible, et l'étape 3 pourra juger chose par chose.
- Le contexte d'un tour ne porte pas la maison entière : la pièce de la personne, ce qui s'y trouve, qui
  est là. Le reste se cherche.

### 3.6 La documentation

- `docs/architecture.md` : le seul document qui dit ce qui est vrai aujourd'hui, mis à jour à chaque
  fusion d'étape. Écrit par la session de la restructuration, pas par celle qui construit.
- `docs/decisions/` : une page courte par décision de toi (le jour, tes mots, pourquoi).
- **Mon choix** : les conceptions et suites d'avant le 2026-12-02 vont dans `docs/history/`, sans être
  corrigées. Le README perd ses renvois vers elles.

### 3.7 Ce que la 0.17.0 laisse à cette étape

Trois restes de la 0.17.0 (fusionnée le 2026-12-06) touchent cette étape. **Mes choix** :

- **Les choses sans nom ne sont plus cherchées à tâtons.** Sur la maison d'essai, après les dix relais
  sans nom, Domo n'essayait jamais les deux relais de la cave (aux identifiants longs). `sync` range
  dans le monde **toutes** les choses que le système connaît, nommées ou non, avec leur genre ; une
  chose sans pièce connue est rangée « pièce inconnue ». Quand Domo cherche « le bureau » en essayant,
  ses candidats viennent de `world_look` (les douze relais sans pièce, cave comprise), pas d'identifiants
  qu'il devine. Quand la personne dit « c'est celui-là », il l'écrit avec `world_set` (nom et pièce) :
  la chose est trouvée une fois pour toutes, sans passer par la mémoire.
- **Une recherche sans résultat ne coûte plus un tour de plus.** Depuis la 0.17.0, un listing qui ne
  trouve rien rend la liste élargie, et Domo choisit dedans : juste, mais 8,5 s pour « allume le
  salon » dans une maison aux noms anglais. Ici, la recherche se fait dans le code de `world_look`, en
  une lecture : nom, noms donnés par les personnes, pièce, genre, identifiant, étiquette de la source,
  sans tenir compte des accents ni des majuscules. Et les noms venus d'une autre langue sont réglés
  **une fois, au branchement** : à la fin du premier `sync`, Domo est réveillé avec les pièces et les
  genres découverts, et leur donne leurs noms dans la langue de la maison (`world_set`). Le prix est payé
  une fois, pas à chaque demande. La liste élargie reste le dernier recours, rendue par le code.
- **La consigne est pleine** (8 989 octets sur 9 000). Cette étape n'y ajoute rien : une phrase n'y
  entre que si une autre, au moins aussi longue, en sort. Ce que Domo doit savoir de la bibliothèque
  tient dans la description de `library_look` et dans la ligne de tête de l'index ; l'index, la pièce de
  la personne et qui est là sont des blocs de données du contexte, hors du texte fixe. L'index change
  rarement : il se place juste après le texte fixe, avant tout ce qui change à chaque tour, pour que le
  cache de l'étape 4 le prenne sans rien déplacer. La limite des 9 000 tient jusqu'à l'étape 4, qui
  récrit la consigne en court.

## 4. Ce qui ne change pas

Les droits, les rôles, le juge et les demandes de oui restent ceux de la 0.17.0 : un geste de `home`
est jugé comme un outil de Domo qui déclare un risque physique. La préparation du tour, la consigne et
les familles d'outils internes ne bougent pas. Le socle non plus : le cœur sans réseau, le coffre, le
code de Domo jamais lancé dans le cœur.

## 5. Ce que ça coûte ou risque

- **Le gardien grossit** d'une connexion durable : c'est la pièce la plus exposée. L'écoute garde ses
  règles (adresse ouverte, zone, secret par référence, nettoyage) et a ses propres tests d'attaque.
- **Le volume** : une maison bavarde envoie des centaines d'événements par minute. L'abonnement filtre à
  la source, le gardien borne, et un lot ne coûte aucun appel à un modèle. À mesurer sur la fausse maison.
- **Ce que perçoit Domo touche la vie privée.** Tes décisions restent la règle (les personnes sont
  prévenues, Domo juge ce qu'il garde) ; la présence n'est montrée à quelqu'un d'autre que si Domo le
  juge utile.
- **La taille** : cinq morceaux dans une seule branche. L'ordre de construction les rend utiles un par
  un : outils de départ, puis `home` (`look`, `act`), puis le monde, puis l'écoute, puis la bibliothèque.

## 6. Tes réponses et mes choix

Tes réponses du 2026-12-05 :

1. Appel direct ou programme : un mélange, que tu me laisses décider, avec deux buts : le plus rapide
   possible et le moins de tokens possible (3.1).
2. Un outil de départ que Domo a changé : « Domo garde le sien » (3.2).
3. La conception : « Oui, lance-la ».

Mes choix, à contredire :

4. Les événements sont traités par l'outil dans le bac à sable, par lots, plutôt que par du code du cœur
   propre à Home Assistant : plus lent d'une seconde au pire, mais la même façon de faire pour tout
   service branché plus tard (3.4).
5. Les gestes et les lectures passent par l'API REST ; la connexion ouverte ne sert qu'à écouter.
6. Les anciennes conceptions vont dans `docs/history/` (3.6).

## 7. Ce qui prouve que c'est fini

- Sur la fausse maison du banc (qui gagne des pièces et un flux d'événements) : branchement par la
  conversation, `sync`, puis « allume le salon » et « éteins tout » justes, avec les temps comparés à
  ceux de la 0.17.0 sur le même banc.
- Un événement de la fausse maison change l'état d'une chose et une présence sans aucun appel à un modèle.
- Un test montre qu'un script d'ouverture ou un événement piégé ne fait sortir aucun secret par l'écoute.
- Domo renomme une chose, relance `sync`, et son nom tient.
- Sur la maison aux relais du banc : après les dix relais sans nom, Domo essaie les deux de la cave ;
  après « c'est celui-là », le « allume le bureau » suivant part droit sur la bonne chose.
- Sur la maison aux noms anglais, sans rien d'appris par une personne : « allume le salon » est juste
  et ne prend pas plus de temps qu'avec une pièce apprise (4,7 s sur le banc de la 0.17.0).
- `prompts/system.md` ne dépasse pas sa taille de la 0.17.0.
- `docs/architecture.md` décrit le code tel qu'il est à la fusion.

## 8. Hors de l'étape

L'accès naturel et le jugement en trois vitesses (étape 3). Les réflexes, la préparation en parallèle,
la consigne courte et la pièce C (étape 4). Les leçons automatiques et le nettoyage (étape 5). Les micros
des pièces, les automatisations créées dans Home Assistant et les autres services (après ton essai).
