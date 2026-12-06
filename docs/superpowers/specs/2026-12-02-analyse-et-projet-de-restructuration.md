# Analyse du projet et projet de restructuration

> **Ce document est la proposition du 2026-12-02, gardée telle que tu l'as acceptée. Il n'est plus
> corrigé.** Quand il contredit une décision (`docs/decisions/`), la conception d'une étape (les
> fichiers `…-etape-N-…-design.md` à côté) ou `docs/architecture.md`, ce sont eux qui ont raison.
>
> Ce qui a changé depuis, et où le lire :
>
> - le juge unique remplace quatre appels de modèle, pas six : les deux lecteurs de la voix restent
>   (conception de l'étape 3, parties 3.4 et 4) ;
> - une phrase qui répond à une demande en attente est lue par ce juge, pas par le réflexe (étape 3,
>   partie 3.4) ;
> - le moteur du niveau 0 est du Python simple, pas un moteur du genre de Cedar (étape 3, partie 6) ;
> - Domo donne des accès par des rôles seulement, pas des clés directes (décision 0031) ;
> - un enfant : ni verrou d'office ni accès naturel pour ce qui peut blesser, et plus aucune protection
>   figée dans le code (décision 0030) ;
> - un verrou ne cède que dans une vraie urgence (décisions 0020 et 0023) ;
> - les modules visés en partie 5.4 ne sont pas un plan : chaque conception d'étape nomme les siens
>   (`world/`, `access/`) ;
> - la bibliothèque est un index dans le contexte et un outil `library_look`, pas des fichiers que Domo
>   parcourt (conception de l'étape 2, partie 3.1) ;
> - vérifier l'état après un geste est fait depuis la 0.17.0, et dans l'outil `home` de l'étape 2 : ce
>   n'est plus un travail de l'étape 4 ;
> - MCP : Domo ne s'y branche pas (décision 0025) ; la « porte ouverte » de la partie 5.2 n'est ni
>   construite ni prévue ;
> - Home Assistant n'est plus le passage prévu vers la maison, c'est un choix : le projet livre des
>   moyens et Domo crée ses connexions (décision 0033). Ce que ça change aux cinq étapes, et le chantier
>   qui s'ajoute après ton essai : `2026-12-06-revue-du-plan-domo-cree-ses-connexions.md` ;
> - réunir les migrations en une seule (partie 8, point 7) reste à trancher avec toi, à l'étape 5 ;
> - les lignes d'état (« en cours », « rien n'est poussé », les comptes de lignes et de tests) datent
>   du 2026-12-02 : la 0.17.0 est fusionnée, et l'étape 2 se construit.

Date : 2026-12-02, sur `main` à b898f0e (0.16.1). Branche : `docs/restructuring`. Rien n'est poussé.

Ce document est une **proposition**. Tes réponses du 2026-12-02 sont en partie 8. Rien n'est commencé
dans le code.

## 1. En bref

- **La base est bonne et doit rester** : le cœur sans internet, le gardien, le coffre, le bac à sable,
  la voix locale, la mémoire avec pgvector, le choix des modèles, le journal, les tests automatiques.
- **Le projet penche du mauvais côté.** Tu veux un Domo qui agit vite, seul, et qui apprend. Le code est
  surtout bâti pour **décider s'il a le droit et demander des oui** : environ 31 000 lignes du cœur
  (un quart) servent aux droits, aux rôles, aux confirmations et aux preuves, avec six lecteurs ou juges
  à base de modèle. Ce qui le fait apprendre (mémoire, leçons, confiance) tient en environ 3 400 lignes.
- **Les trois plaintes de ton essai viennent de l'architecture, pas de petits défauts** :
  - *Trop lent* : chaque geste passe par le modèle plusieurs fois, plus un juge à base de modèle, et la
    maison est pilotée par un outil que Domo s'est écrit lui-même (aucun code Home Assistant n'existe).
  - *Redemande sans arrêt* : la consigne de Domo (`prompts/system.md`) consacre la moitié de ses lignes
    aux demandes en attente, aux oui, aux preuves. Le modèle lit surtout « demande ».
  - *Refait les mêmes erreurs* : rien ne vérifie l'état réel après un geste, et une erreur ne devient pas
    une leçon d'elle-même.
- **Ton idée sur les droits est la bonne direction** : partir de ce qu'une personne peut déjà faire
  physiquement. Je la développe en partie 4. Elle supprime la plupart des oui, rend la décision
  instantanée, et règle en même temps le problème de la voix mal reconnue.
- **Recommandation** : pas de réécriture complète. Une restructuration en cinq étapes (partie 7), chacune
  une branche et une fusion, qui remplace le chemin « décider et agir » et garde le reste.

## 2. Ce qui a été fait (5 semaines, 0.1 à 0.16.1, plus la 0.17.0 en cours)

| Bloc | Où | Taille |
|---|---|---|
| Outils de Domo, catalogue, suites d'actions | `tools/`, `madetools/`, `toolsdb/` | ~40 000 lignes |
| Droits, rôles, confirmations, preuves, personnes | `policy/`, `confirmations/`, `people/`, `accounts/`, `proofs/`, `identity/`, `devices/`, `trust/` | ~31 000 lignes |
| Tour de conversation | `conversation/`, `chat/` | ~11 700 lignes |
| Canaux (page, API, voix) | `channels/` | ~11 300 lignes |
| Modèles, budget, voix locale | `llm/`, `domo-speech` | ~11 600 lignes |
| Mémoire, leçons, plans | `memory/`, `learning/`, `plans/` | ~3 800 lignes |
| Gardien, bac à sable, commun, programme texte | 4 paquets | ~8 000 lignes |

En tout : environ 143 000 lignes de code et 211 000 lignes de tests (8 156 tests), 76 migrations,
18 conceptions (environ 750 Ko) et des suites de plus de 200 Ko.

**Décisions de fond prises avec toi, que ce projet garde toutes** : Domo démarre sans rien et apprend
tout ; il juge d'abord et ne demande que si c'est vraiment nécessaire ; « possible » = moyens physiques +
droit de la personne ; les outils sont à lui ; il choisit son modèle ; il crée les personnes ; il dit
l'irréversible une fois puis fait ; il parle court, en mots simples ; le socle de sécurité reste dans le
code.

**En cours** : la 0.17.0 « il sait ce qu'il a fait, et fait est vrai » (`feat/he-knows-what-he-did`,
94 fichiers). Ensuite prévu : la pièce C (« seulement ce qui te sert »), puis ton essai.

## 3. Ce qui ne va pas dans la direction prise

### 3.1 Chaque phrase de toi devient une règle de plus

Chaque décision a été traduite en code et en consigne : 139 types d'actions, quatre rôles plus des
rôles créés sous un plafond de 49 types, et **cinq mécanismes qui se recouvrent** pour dire « d'accord
d'avance » ou « interdit » (règles de droits, consignes du propriétaire, règles de l'ancien
propriétaire, accords permanents, promesses d'accès). Six appels de modèle différents jugent ou lisent
un oui (`yes_judge`, `yes_weighing`, `confirm_classifier`, `exception_at_opening`, `whose_voice`,
`attention`). Une action passe par 8 à 10 couches de décision (`conversation/execution.py:2277`, une
seule fonction de 452 lignes).

Résultat : plus tu demandes d'autonomie, plus le code grossit pour encadrer cette autonomie. C'est
l'inverse de ce qu'il faut.

### 3.2 Il ne sait pas où sont les gens ni ce qu'ils tiennent

Il n'existe aucune notion de pièce, de présence ou de possession. La place du micro existe
(`Moment.place`) mais n'est jamais remplie. Sans ça, Domo ne peut ni appliquer ton idée sur les droits,
ni prendre des initiatives dans la maison (chantier E), ni savoir qui est là pour le scénario des
vacances.

### 3.3 La maison passe par le chemin le plus lent

Pour « allume le salon », Domo appelle le modèle, demande la liste de la maison à son propre outil,
rappelle le modèle, agit, rappelle le modèle pour la phrase. Home Assistant sait déjà tout ça : les
pièces (zones), les appareils, leur état, et il dit depuis la 2026.10 si un outil lit ou modifie. Domo
n'en profite pas parce que rien ne le relie à Home Assistant à part l'outil qu'il s'est construit (et qui
a raté sa construction 11 fois pendant ton essai).

### 3.4 Le tour fait tout l'un après l'autre

`prepare_turn` (652 lignes) fait environ 53 lectures en base l'une après l'autre ; la recherche en
mémoire est refaite dans chaque appel au juge ; à la voix, chaque phrase passe d'abord par un petit
modèle (« attention ») puis éventuellement par un lecteur du oui, avant le vrai tour. La consigne
contient l'heure à la minute près, donc le cache du fournisseur rate d'un tour à l'autre
(`prompts/__init__.py:145`).

### 3.5 La documentation ne dit plus ce qui est vrai

Il n'y a pas de document d'architecture à jour : la conception du 2026-10-28 est remplacée par morceaux
dans huit conceptions suivantes. Cinq documents renvoient à des dossiers `audits/` et `plans/` qui
n'existent pas dans le dépôt public. Les décisions que tu as prises sont éparpillées entre conceptions,
suites et notes de session.

### 3.6 Le code est difficile à faire évoluer

28 fonctions de plus de 150 lignes ; `confirmations/service.py` fait 4 575 lignes ; le mot `Standing`
veut dire deux choses ; `Access` est défini deux fois ; une centaine d'imports cachés dans des fonctions
(signe de dépendances circulaires) ; du code qui ne sert qu'aux tests. Les noms suivent le style « mots
simples » des messages (`_decided_again`, `read_the_person_again`) : cette règle vaut pour ce que Domo
dit aux gens, pas pour le code, où des termes techniques précis sont plus clairs. Et 8 156 tests très fins
figent la façon de faire plus que le résultat : chaque changement en casse des centaines.

## 4. Les droits refaits : l'accès naturel

### 4.1 L'idée

Ta remarque : quelqu'un dans la maison peut appuyer sur l'interrupteur du mur ; quelqu'un qui a la clé
peut ouvrir la porte. Domo ne devrait pas lui demander plus que la maison elle-même.

J'en fais la règle de base : **ce qu'une personne peut faire de ses mains, là où elle est, avec ce
qu'elle a, Domo le fait pour elle, tout de suite, sans juge ni oui.** Le code calcule ça en moins d'une
milliseconde.

Trois couches seulement :

1. **L'accès naturel**, calculé à partir de faits :
   - *là où elle est* : dans une pièce → ce qui se commande au mur ou à la main dans cette pièce
     (lumières, volets, prises, télé, son) ; dans la maison → ce qui est commun ;
   - *ce qu'elle a* : la clé de la maison → la porte d'entrée ; le code de l'alarme → l'alarme ; son
     téléphone, ses comptes, son agenda → les siens ;
   - *ce qui est à elle* : sa chambre, ses affaires, ses messages.
2. **Les clés** : ce qu'on lui donne en plus. Commander la maison à distance, se servir de la voiture,
   lire l'agenda commun. Une clé est donnée par celui à qui la chose appartient, ou par Domo s'il le
   juge bon dans ce que le propriétaire permet. Elle peut avoir une fin (« jusqu'à dimanche »).
3. **Les verrous** : ce que le propriétaire ou un parent interdit, comme une sécurité enfant. Le four
   pour un enfant, le bureau pour un invité. Un verrou passe toujours avant le reste, même sur ce que la
   personne pourrait faire de ses mains.

**Les rôles restent, sous une autre forme** (ta réponse du 2026-12-02) : un rôle est un ensemble de clés
et de verrous qui porte un nom (« enfant », « ami », « voisin »), qu'on pose sur une personne ou qu'on lui
retire d'un coup. Toi ou Domo pouvez en créer et les changer. C'est la façon simple d'ajouter ou de
retirer des accès à quelqu'un, y compris ce qu'il aurait physiquement.

**À distance, c'est Domo qui juge** (ta réponse du 2026-12-02) : quelqu'un qui vit ici mais n'est pas à
la maison n'a pas de clé « la maison à distance » par défaut. Domo juge selon le contexte : un enfant
qui vient de sortir seul et a oublié d'éteindre une lumière ou d'allumer l'alarme fait une demande
cohérente. Une clé donnée exprès ou un verrou passent avant ce jugement.

Le jugement de Domo (un seul juge, un seul appel de modèle) ne sert plus que **dans la zone grise** :
une chose qui n'est ni naturelle, ni donnée par une clé, ni verrouillée ; ou ce qui coûte de l'argent au-
delà de l'habituel ; ou ce qui ne se défait pas ; ou ce qui touche quelqu'un d'autre. Le socle reste dans
le code : secrets, limites de dépense, verrous, choses privées des autres.

### 4.2 Ce que ça change

- **La plupart des gestes de la maison ne demandent plus rien** : pas de juge, pas de oui, pas de modèle
  pour décider. C'est la plus grosse partie du temps gagné et des « tu veux que… ? » supprimés.
- **La voix n'a plus besoin de savoir qui parle pour la maison.** Pour l'interrupteur du salon, il suffit
  de savoir que la voix vient du salon : n'importe qui là-bas pourrait appuyer sur le mur. Savoir qui
  parle ne compte plus que pour ce qui est personnel (ses messages) ou ce qui demande une clé. C'est
  exactement la question laissée ouverte par le chantier D (« ce qu'une personne mal reconnue peut
  faire »).
- **Les enfants et les invités sont décrits par des faits**, plus par des rôles fermés : un enfant qui vit
  ici a l'accès naturel de la maison, moins les verrous que ses parents ont posés.
- **Cinq mécanismes en deviennent deux** (clés et verrous), que les rôles regroupent. Les règles de
  droits par type d'action, le plafond de 49 types, les accords permanents et les promesses d'accès
  deviennent des clés ou des verrous.
- **Les demandes de oui deviennent rares** et toujours pour une raison qu'on comprend : demander une clé à
  celui à qui la chose appartient, ou une preuve pour ce qui est sensible.

### 4.3 Ce qu'il faut pour le construire

- **Des pièces et des choses** : Domo apprend les pièces et les appareils, en commençant par les zones
  de Home Assistant (qui les a déjà). Chaque chose a une place, un propriétaire et un effet (lit,
  modifie, ne se défait pas, coûte). Ce sont les fonctions de la bibliothèque qui le déclarent
  (partie 5.2).
- **La présence** : la pièce du micro qui a entendu, la présence de Home Assistant, le Wi-Fi du
  téléphone. Chaque fait a un degré de confiance.
- **Le moteur** : du Python simple au départ (faits + trois couches), testé seul. Cedar (le moteur de
  règles d'AWS, embarquable, quelques microsecondes) est une option si on veut que Domo écrive lui-même
  des règles vérifiables. Biscuit (des jetons qu'on peut restreindre) plus tard, pour donner une clé à un
  téléphone ou à un invité.

### 4.4 Le jugement en trois vitesses

Demandé le 2026-12-02 : un système de jugement plus cohérent et plus rapide, à la manière des systèmes
très rapides qui ne répondent que par oui ou par non.

**Ce qui ne va pas aujourd'hui.** Le juge est un appel à un modèle moyen (jamais plus petit), qui lit un
dossier JSON et une consigne de 8 Ko faite d'exceptions écrites l'une après l'autre
(`prompts/yes_judge.md`), et qui choisit entre six verdicts. Il prend jusqu'à 40 secondes au pire
(rassembler 5 s, monter le dossier 15 s, l'appel 20 s). Cinq autres appels de modèle jugent des
morceaux de la même question (un oui en mots, le oui d'un autre, une exception, la voix, l'attention).
Le même genre de demande peut donc être jugé de façons différentes selon l'endroit où elle passe, et le
modèle doit appliquer à la lettre des règles qu'il vaudrait mieux laisser au code.

**La proposition : une seule question, trois vitesses.** La question est toujours la même : « est-ce que
Domo le fait maintenant ? ». Trois niveaux y répondent l'un après l'autre, du plus rapide au plus lent,
et **le premier qui est sûr décide** :

| Niveau | Ce que c'est | Temps | Ce qu'il peut répondre |
|---|---|---|---|
| 0. Le code | l'accès naturel, les clés, les verrous, le socle (un moteur de règles du genre de Cedar, qui ne répond que « autorisé » ou « refusé ») | moins d'une milliseconde | oui, non, ou « pas de règle » |
| 1. Le réflexe | un petit modèle local qui ne répond que par oui ou non, avec un degré de certitude | 10 à 150 ms | « fais », ou « pas sûr » |
| 2. Le juge | un modèle qui réfléchit, avec le dossier et des principes courts | 1 à 3 s | fais, demande, ou ne fais pas, avec une raison d'une ligne |

- **La plupart des gestes s'arrêtent au niveau 0.** Une lumière dans la pièce où l'on est, une porte quand
  on a la clé : oui. Un verrou : non.
- **Le niveau 1 ne sert que quand aucune règle ne s'applique**, et il est volontairement limité : il
  peut seulement dire « fais » pour ce qui se défait, ne coûte rien et n'appartient pas à quelqu'un
  d'autre. Il ne refuse jamais et ne passe jamais un verrou ; s'il n'est pas sûr, il passe la main. Un
  modèle qui répond en un seul mot (« oui » ou « non ») ne fait qu'un passage de calcul, d'où sa vitesse.
  Le même petit modèle sert aussi à lire « est-ce que cette phrase est un oui à cette demande ? ».
- **Le niveau 2 est le seul juge qui réfléchit.** Il remplace les six appels d'aujourd'hui. Il décide
  seulement s'il faut faire ; **à qui demander et quelle preuve, c'est le code qui le déduit** (à qui la
  chose appartient, si elle est sensible). Ses verdicts passent de six à trois, et sa consigne redevient
  quelques principes au lieu d'une liste d'exceptions. Domo choisit le modèle : il peut le confier à un
  fournisseur très rapide.
- **Le réflexe apprend des décisions du juge** : chaque verdict du niveau 2, et ce qui s'est passé ensuite
  (la personne a défait, s'est plainte, ou rien), devient un exemple. Pendant les moments calmes, Domo
  réentraîne son petit modèle sur ces exemples. Plus il connaît la maison, plus il décide vite, et une
  erreur corrigée ne revient pas. C'est la même idée que la mémoire, appliquée au jugement.
- **Au démarrage**, le niveau 1 est éteint : il n'a rien appris. Domo l'allume quand il a assez
  d'exemples et qu'il se trompe assez rarement sur les derniers (mesuré, pas supposé).

Ce que ça donne : le temps moyen du jugement tombe presque à zéro, deux demandes semblables sont jugées
pareil, et le seul appel lent devient rare et réservé à ce qui le mérite.

**Ce qui reste à vérifier** : quel petit modèle (un encodeur de type ModernBERT, ou un petit modèle de
langage qui répond en un seul mot), sa vitesse sur ton serveur, et combien d'exemples il lui faut. Les
chiffres de vitesse ci-dessus viennent de publications et de vendeurs, pas de nos mesures.

**Plus tard, à surveiller** : des puces qui gravent un modèle dans le silicium (Taalas annonce environ
17 000 tokens par seconde pour un modèle de 8 milliards de paramètres) rendraient même le juge qui
réfléchit presque instantané. Rien de disponible pour une maison aujourd'hui.

## 5. Le reste de la restructuration

### 5.1 Un tour rapide

- **Des réflexes appris** : ce que Domo a déjà réussi pour une phrase (« allume le salon »), il le refait
  sans réfléchir : petite reconnaissance locale de l'intention + accès naturel + geste + vérification. Il
  n'appelle le modèle que s'il n'est pas sûr. Ce n'est pas une règle écrite à l'avance : c'est sa mémoire
  de ce qui marche, qu'il corrige quand il se trompe.
- **Vérifier avant de dire « c'est fait »** : relire l'état réel après chaque geste. C'est la cause
  directe des neuf « c'est fait » faux.
- **Tout en parallèle** dans la préparation du tour ; la mémoire cherchée une seule fois ; l'heure sortie
  de la consigne fixe pour que le cache tienne ; à la voix, la recherche en mémoire commence pendant que
  la personne parle et la voix commence dès la première phrase.
- **Une consigne courte** : quand les oui deviennent rares, la moitié de `system.md` disparaît.
- Visée, à mesurer : un geste simple en moins d'une seconde et demie à l'écrit par un réflexe ; deux à
  trois secondes quand le modèle doit réfléchir.

### 5.2 Brancher des outils facilement

Ton choix du 2026-12-02 : **pas de serveur MCP, principalement le « mode code » d'Anthropic.**

- **Le « mode code »** (Anthropic, novembre 2025) : au lieu de recevoir une longue liste d'outils et de
  faire revenir chaque résultat dans la conversation, Domo voit ses outils comme une **bibliothèque de
  fonctions** (des fichiers qu'il parcourt, avec leur description). Il écrit un petit programme qui les
  appelle, enchaîne, filtre et vérifie, et qui tourne dans le bac à sable. Seul le résultat utile revient
  au modèle : « éteins tout » devient un programme qui lit ce qui est allumé, éteint, relit l'état et
  rend une ligne, au lieu de 67 000 tokens relus trois fois. Les outils se découvrent quand il en a
  besoin, donc la consigne reste courte et le cache tient.
- **Ça prolonge ce qui existe** : le bac à sable, la sortie réseau par le gardien avec les secrets
  injectés par référence, et « les outils sont à Domo ». Un outil de départ et un outil que Domo s'écrit
  ont la même forme : un module de la bibliothèque. Brancher un nouveau service, c'est ajouter un
  module, écrit par le projet ou par Domo.
- **Home Assistant comme premier outil de départ** : un module qui parle à son API (REST pour agir et
  lire, WebSocket pour les événements). Il donne les pièces, les appareils et leur état, avec des
  fonctions qui agissent sur plusieurs appareils d'un coup et qui rendent l'état réel après le geste.
  Le flux d'événements est tenu par le gardien et alimente la perception en continu.
- **Ce que le code garde** : chaque fonction de la bibliothèque déclare son effet (lit, modifie, ne se
  défait pas, coûte, sort de la maison). Quand le programme appelle une fonction qui agit, l'appel passe
  par le jugement (partie 4.4) **avant** de partir, geste par geste : écrire du code ne donne aucun droit
  de plus. Un programme qui lit du contenu extérieur (un mail, une page) ne peut pas en tirer une action
  à lui seul : les données lues sont marquées comme venues de dehors.
- **Une porte reste ouverte** : si un jour un service n'existe que sous forme de serveur MCP, on pourra en
  faire un module de la bibliothèque. Ce n'est pas construit.

### 5.3 Apprendre de ses erreurs

- **Les leçons naissent d'elles-mêmes** : quand une personne le corrige, quand un outil échoue, quand l'état
  réel n'est pas celui attendu. Le code note le fait ; Domo écrit la leçon ; les deux ou trois leçons les
  plus proches reviennent dans le tour suivant (méthode « ReasoningBank », publiée en 2026).
- **Un temps de réflexion quand la maison est calme** : il relit sa journée, réunit les souvenirs, répare
  ses outils. La relecture de la mémoire existe déjà, on l'élargit.

### 5.4 Le code

Découpage cible du cœur, par rôle et non par historique des chantiers :

| Module | Ce qu'il fait | Ce qu'il remplace |
|---|---|---|
| `world/` | personnes, pièces, choses, présence, propriétaires | `people/`, `accounts/`, `household/`, `devices/`, `identity/` |
| `access/` | accès naturel, clés, verrous, juge unique, preuves | `policy/`, `confirmations/` (en grande partie), `proofs/`, `trust/` |
| `turn/` | le tour, les réflexes, la préparation en parallèle | `conversation/`, `chat/` |
| `act/` | lancer un geste, vérifier l'état, suites d'actions | `conversation/execution.py`, `tools/chain.py` |
| `memory/` | souvenirs, leçons, réflexes, réflexion | `memory/`, `learning/`, `plans/` |
| `perceive/` | événements de la maison, de la voix, du temps | nouveau |
| `tools/` | la bibliothèque du mode code : outils de départ et outils de Domo | `tools/`, `madetools/`, `toolsdb/`, `outward/` |
| `channels/`, `llm/`, `texts/` | inchangés dans leur rôle | |

Avec ça : des noms techniques dans le code ; plus de fonction de plus de 150 lignes ; le code mort retiré ;
les 76 migrations réunies en une seule (aucune installation réelle n'existe ; ton instance d'essai
repartirait d'une base neuve) ; et des tests réorganisés autour de **scénarios** (une maison simulée, une
phrase, ce qui doit se passer, en combien de temps) plutôt que de milliers de tests de détail.

### 5.5 La documentation

- **Un seul document d'architecture vivant** (`docs/architecture.md`), mis à jour à chaque fusion. C'est
  lui qui dit ce qui est vrai aujourd'hui.
- **Une page courte par décision** (`docs/decisions/`) : ce que tu as décidé, le jour, pourquoi. Elles
  reprennent les décisions aujourd'hui dispersées dans les conceptions et les notes.
- **Les anciennes conceptions et suites vont dans `docs/history/`**, marquées comme dépassées. On ne les
  corrige plus.
- **Des conceptions plus courtes** pour les prochains chantiers : deux à quatre pages, pas quinze.
- Le README redevient un guide d'installation ; ce qu'on peut demander à Domo va dans un guide à part.

### 5.6 Ce qui existe ailleurs (vu le 2026-12-04)

Des agents « toujours actifs » arrivent : **dots** d'OpenAI (septembre 2026) et **Grok Bot** de SpaceXAI
(août 2026) dans le nuage, **Hermes Agent** (Nous Research) et **OpenClaw** en logiciel libre à installer
soi-même. Ils ressemblent à Domo sur un point important : ils tournent en continu, ont leur propre
ordinateur ou bac à sable, retiennent les préférences, apprennent des routines et ne reviennent que
pour ce qui demande un accord. Et ils le font avec un cœur **bien plus simple** : quelques fichiers de
mémoire, des compétences qu'ils écrivent eux-mêmes, l'exécution de code, peu de règles d'accord.

Ce qu'aucun ne fait : **une maison** (pièces, présence, appareils), **plusieurs personnes** avec des accès
différents, la voix locale, et un socle de sécurité dans le code (cœur isolé, gardien, coffre). dots et
Grok Bot envoient tout chez leur fournisseur et imposent leur modèle ; OpenClaw a un mode par défaut jugé
« incroyablement risqué » par la presse ; Hermes est pensé pour une seule personne.

Ce que j'en tire pour la restructuration :

- **La direction est confirmée** : rendre le cœur de l'agent simple, et mettre l'effort là où Domo est
  unique (la maison, les gens, la sécurité).
- **Reprendre leurs bonnes idées, pas leur code** : la boucle d'apprentissage de Hermes (une leçon et une
  compétence écrites après une erreur réparée, un tri régulier de ce qui ne sert plus), le format de
  compétences `SKILL.md` (standard agentskills.io, déjà prévu par « domaines et skills »), les routines
  montrées une fois de Grok Bot. Construire sur Hermes ou OpenClaw obligerait à refaire leur modèle de
  sécurité et à y ajouter plusieurs personnes : plus de travail que de garder notre socle.

Sources : https://openai.com/index/introducing-dots/ ; https://grok.com/news/introducing-grok-bot ;
https://www.deeplearning.ai/the-batch/hermes-agent-challenges-openclaw ;
https://parallel.ai/articles/openclaw-vs-nousresearch-hermes.md (pages d'éditeurs et presse, rien essayé).

## 6. Ce qui ne bouge pas

Le cœur sans internet et le gardien seul à sortir ; aucun secret montré à un modèle ni à un programme ;
le code de Domo jamais exécuté dans le cœur ; le journal ; les limites de dépense dans le code ; le choix
du modèle par Domo ; la voix locale ; tout ce que Domo dit, c'est lui qui l'écrit ; ses outils sont à lui.

## 7. Les étapes proposées

Chaque étape : une branche, une conception courte, une fusion par demande de fusion, et la mesure des
temps sur le banc de la maison simulée avant et après.

1. **Finir la 0.17.0 en cours, puis geler les nouveautés.** La pièce C (« seulement ce qui te sert ») est
   reprise dans l'étape 4 au lieu d'être construite sur l'ancien tour.
2. **Les pièces, les choses et Home Assistant** : la bibliothèque du mode code (outils de départ et
   outils de Domo sous la même forme), Home Assistant comme premier module, flux d'événements, pièces et
   présence. En même temps : le document d'architecture et les
   pages de décisions.
3. **L'accès naturel** : les trois couches, les rôles refaits en ensembles de clés et de verrous, et le
   jugement en trois vitesses (partie 4.4, avec le niveau 1 éteint au départ) remplacent les droits
   actuels et la plupart des confirmations. C'est l'étape la plus grosse.
4. **Le tour rapide** : réflexes, vérification après chaque geste, préparation en parallèle, consigne
   courte, cache qui tient, et la pièce C.
5. **Les leçons et le nettoyage** : leçons automatiques, réflexion au calme, code mort, migrations
   réunies, tests réorganisés.

Puis ton essai en vrai, avec ta maison branchée par Home Assistant : **à la fin des cinq étapes** (ta
réponse du 2026-12-02), un seul essai sur la version restructurée entière.

Lancée le 2026-12-05 (« on peut lancer la restructuration »). Le coordinateur crée et suit les sessions
qui construisent ; chaque étape a sa conception courte dans ce dossier, écrite et relue par la session
de la restructuration.

## 8. Tes réponses et ce qui reste ouvert

Tes réponses du 2026-12-02 :

1. **L'ordre** : la restructuration passe **avant le reste** (Android, « le premier mot plus vite »,
   « Domo répond pendant qu'il travaille »). On finit la 0.17.0, puis les cinq étapes.
2. **L'accès naturel** : « oui sur ce principe, mais en gardant un système de rôle (peut-être modifié)
   afin de permettre quand même d'ajouter ou de retirer des accès, même disponibles physiquement pour la
   personne, facilement ». Les rôles deviennent des ensembles de clés et de verrous (partie 4.1).
3. **À distance** : pas de clé par défaut, « cela repart au jugement de Domo, qui jugera en fonction du
   contexte » (partie 4.1).
4. **La pièce C** : construite dans l'étape 4, sur le nouveau tour.
5. **Les outils** : « je préfère ne pas utiliser de serveur MCP mais principalement le mode code
   d'Anthropic » (partie 5.2).
6. **Le jugement** : un système d'IA très rapide qui ne répond que par oui ou non, c'est le réflexe du
   niveau 1 (partie 4.4).

Encore ouvert, avec ma proposition :

7. **Les migrations** : les réunir en une seule à l'étape 5, ce qui remet à zéro la base de ton instance
   d'essai.
8. **La documentation** : les anciennes conceptions déplacées dans `docs/history/`, un seul document
   d'architecture tenu à jour, une page par décision (étape 2).

## 9. Sources de la veille

- Home Assistant, API WebSocket : https://developers.home-assistant.io/docs/api/websocket/ ; API REST :
  https://developers.home-assistant.io/docs/api/rest/
- Anthropic, mode code : https://www.anthropic.com/engineering/code-execution-with-mcp ;
  cache : https://platform.claude.com/docs/en/build-with-claude/prompt-caching
- Cedar en Python : https://pypi.org/project/cedarpy/ ; Biscuit : https://github.com/eclipse-biscuit/biscuit-python
- Sécuriser un agent qui lit du contenu extérieur : https://arxiv.org/abs/2506.08837 ; CaMeL :
  https://arxiv.org/abs/2503.18813
- Apprendre de ses erreurs (ReasoningBank) : https://arxiv.org/abs/2509.25140
- Juges qui répondent en un seul mot : https://www.arxiv.org/pdf/2602.18583 ; petits juges contre grands
  juges : https://www.splunk.com/en_us/blog/learn/llm-judges-vs-slm-judges.html ; un classificateur
  ModernBERT sur processeur : https://huggingface.co/prvn-ramesh/query-classifier-onnx
- Taalas HC1 : https://heise.de/-11185112
- Voix : Kyutai STT/TTS français https://huggingface.co/kyutai/stt-1b-en_fr ; fin de tour Smart Turn
  https://github.com/pipecat-ai/smart-turn ; reconnaissance des voix WeSpeaker
- Bac à sable : https://pydantic.dev/articles/pydantic-monty ; gVisor vs Firecracker
  https://fly.io/learn/firecracker-vs-gvisor/

Les chiffres de performance des sources viennent surtout des éditeurs eux-mêmes et sont à mesurer chez
nous avant de compter dessus.
