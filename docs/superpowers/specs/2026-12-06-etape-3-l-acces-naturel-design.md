# Étape 3 : l'accès naturel — conception courte

Date : 2026-12-06. Troisième des cinq étapes de la restructuration
(`2026-12-02-analyse-et-projet-de-restructuration.md`, parties 4.1 à 4.4). Taille : grande. Elle part de
`main` après la fusion de l'étape 2 (0.18.0). Version visée : 0.19.0. Branche proposée :
`feat/natural-access`.

« Mon choix » marque ce que j'ai tranché sans toi ; la liste est en partie 6.

## 1. Ce qui change pour toi

- **Un geste de la maison part tout de suite.** Tu es dans le salon, tu dis « allume » : aucun juge,
  aucun oui, aucun appel à un modèle pour décider. Le code le sait en moins d'une milliseconde.
- **À la voix, la pièce suffit.** Pour la lumière du salon, il suffit que la voix vienne du salon :
  n'importe qui là-bas pourrait appuyer sur le mur. Savoir qui parle ne compte plus que pour ce qui est
  personnel (tes messages) ou ce qui demande une clé.
- **Domo ne demande plus que pour une raison qu'on comprend** : la chose est à quelqu'un d'autre, elle
  coûte, elle ne se défait pas, ou il doute que ce soit bien toi.
- **Donner ou retirer un accès se dit en une phrase.** « Les enfants n'ont plus la console après 20 h »,
  « le voisin peut ouvrir le garage jusqu'à dimanche », « donne-lui le rôle d'ami ».
- **Loin de la maison, Domo juge** : un enfant qui vient de sortir et a oublié une lumière est écouté ;
  un inconnu qui demande d'ouvrir la porte ne l'est pas.
- **Deux demandes semblables sont jugées pareil** : il n'y a plus qu'un juge.

## 2. Ce qui existe aujourd'hui (mesuré sur la 0.17.0)

- 139 types d'actions, dont les droits tiennent dans une quinzaine d'ensembles écrits dans le code
  (`policy/catalog.py`, 1 800 lignes) : qui peut par défaut, réservé au propriétaire, plafond des rôles…
- Une action traverse quinze étapes avant de partir (`conversation/execution.py`, `_handled`), dont
  jusqu'à deux appels au juge.
- Sept tables disent « d'accord d'avance » ou « interdit » : `policy_rights`, `role_accesses`,
  `access_promises`, `owner_directives`, `former_rules_kept`, `standing_agreements`, `action_kinds`.
- Quatre appels de modèle jugent un oui ou un droit (`yes_judge` 8 Ko, `yes_weighing`,
  `confirm_classifier`, `exception_at_opening`), et un cinquième écrit les droits à partir de tes mots
  (`rights_writer`, 15 Ko).
- `policy/` et `confirmations/` font 22 700 lignes, avec 861 tests qui figent la façon de faire.

L'étape 2 a apporté ce qui manquait : les pièces, les choses, à qui elles sont, la présence.

## 3. Ce qui est construit

### 3.1 Une seule question, posée à un seul endroit

Un module `access/` répond à une question : **« est-ce que Domo le fait maintenant ? »**. Tout ce qui
agit y passe (un appel direct, un geste d'un programme, une idée de Domo), avec les mêmes faits :

- **qui** demande (une personne, « quelqu'un » qu'on n'a pas reconnu, ou Domo de lui-même) et à quel
  point c'est sûr ;
- **où** elle est (une pièce, la maison, dehors, inconnu) : la présence de l'étape 2 ;
- **sur quoi** : la ou les choses visées, leur pièce, à qui elles sont ;
- **l'effet** : lit, change et se défait, ne se défait pas, coûte, sort de la maison.

### 3.2 Niveau 0 : le code (moins d'une milliseconde)

Une fonction pure, testée seule, qui répond **oui**, **non** ou **pas de règle**. Dans l'ordre :

1. **Le socle** : ce que le code garantit toujours (secrets, plafonds de dépense, succession, coffre).
2. **Les verrous** : posés sur une personne, un rôle ou tout le monde, pour une chose, une pièce ou un
   genre de chose. Un verrou gagne toujours. → non.
3. **L'accès naturel** → oui, pour lire ou pour un geste qui se défait, quand :
   - la personne est dans la pièce de la chose (ou la chose est commune et elle est dans la maison), et
     la chose se commande à la main (lumière, volet, prise, télé, son) ;
   - ou elle tient ce qui l'ouvre (la clé de la maison → la porte d'entrée, le code → l'alarme) ;
   - ou la chose est à elle (sa chambre, son agenda, ses souvenirs, ses notes), où qu'elle soit.
4. **Les clés** : ce qu'on lui a donné en plus, sur une chose, une pièce, un genre ou une action de
   Domo, avec si besoin une fin, des heures, un montant ou un nombre de fois. → oui.
5. Sinon : **pas de règle**, et c'est le jugement qui répond (3.4).

Ce qui coûte, ne se défait pas ou touche la chose d'un autre n'est jamais « naturel » : il faut une clé,
ou le jugement. **Pour un enfant**, ce qui peut blesser ou ouvrir la maison (ce qui chauffe, la porte
d'entrée, le garage, l'alarme) n'est pas naturel non plus : pas de verrou posé d'office, mais « pas de
règle », donc Domo juge avec le contexte (son âge, un adulte à côté, l'heure). Un parent peut poser un
verrou ou donner une clé pour ne plus qu'il juge.

### 3.3 Les actions de Domo lui-même

Les 139 types ne sont pas des gestes de la maison (créer une personne, changer un réglage, garder un
souvenir…). Ils suivent la même règle, avec une seule déclaration par action au lieu des quinze
ensembles : **son effet** et **à qui est ce qu'elle touche** :

- à la personne (ses souvenirs, ses notes, son nom pour Domo, ses moyens de preuve) → accès naturel ;
- à la maison (les personnes, les rôles, les réglages) → une clé, que le rôle donne ;
- à quelqu'un d'autre → c'est à lui qu'on demande ;
- à Domo (ses outils, sa mémoire, ses modèles) → Domo juge.

### 3.4 Le jugement : un seul juge, trois verdicts

- Quand le code n'a pas de règle, **un** appel à un modèle répond : **fais**, **demande** ou **ne fais
  pas**, avec une raison d'une ligne. Il remplace `yes_judge`, `yes_weighing`, `confirm_classifier` et
  `exception_at_opening`. Sa consigne tient en quelques principes (moins de 2 Ko au lieu de 8).
- Son dossier est court : la personne, où elle est, ses mots, la chose (sa pièce, à qui elle est),
  l'effet, pourquoi le code n'a pas tranché, et les souvenirs déjà rappelés pour le tour (plus de
  recherche refaite pour le juge).
- **À qui demander et quelle preuve, c'est le code qui le déduit** : à celui à qui la chose appartient ;
  pour une chose de la maison, à toi ou à un adulte qui en a la clé ; une preuve quand il doute de qui
  parle et que la chose est sensible.
- Tes phrases restent lues par lui : une clé ou un verrou garde les mots de celui qui l'a posé
  (« sauf si sa mère est là »), et le juge les lit quand ils comptent. Plus de langage de règles à part.
- S'il ne répond pas à temps (3 s) : Domo demande à la personne ; pour une idée de Domo, il ne fait pas.
- **Le réflexe (niveau 1) n'est pas allumé à cette étape.** Sa place est prête, et chaque verdict du
  juge est gardé avec ce qui s'est passé ensuite (défait, corrigé, rien) : ce sont les exemples dont le
  petit modèle apprendra à l'étape 4.

### 3.5 Les rôles, les clés et les verrous

- **Un rôle est un ensemble de clés et de verrous qui porte un nom.** Les quatre rôles d'aujourd'hui
  deviennent quatre ensembles de départ, rangés en base et plus dans le code : toi ou Domo pouvez les
  changer, en créer, les poser et les retirer. Le plafond de 49 types disparaît.
- **Qui donne une clé** : celui à qui la chose appartient, sur sa chose ; toi sur tout ce qui est à la
  maison. Domo, lui, donne des accès **par des rôles seulement** (un rôle pour une seule personne est
  possible), comme tu l'as décidé le 2026-11-24, et jamais sur le socle. Un rôle que plus personne ne
  porte est supprimé.
- **Qui pose un verrou** : toi sur n'importe qui ; un adulte de la maison sur un enfant ; chacun sur ce
  qui est à lui (« personne dans ma chambre ») ; Domo s'il le juge nécessaire.
- Domo les écrit lui-même, par des outils simples (`key_give`, `lock_set`, `role_set`…) : plus de modèle
  à part pour traduire tes phrases en droits.
- Un contenu venu de dehors ne peut ni créer une clé ni lever un verrou : ces outils ne partent que dans
  le tour d'une personne qui en a le droit, ou sur une idée de Domo passée par le juge.

### 3.6 Loin de la maison

Dehors, l'accès naturel ne donne que ce qui est à soi. Pour une chose de la maison : un verrou → non ;
une clé donnée exprès → oui ; sinon le juge, avec le contexte (depuis quand elle est partie, avec qui,
ce qu'elle demande). C'est ta réponse du 2026-12-02.

### 3.7 Ce qui disparaît

- `policy/` et la plus grande part de `confirmations/` : remplacés par `access/`. Les sept tables
  deviennent trois : `keys`, `locks`, `roles`. Une demande qui attend un oui reste (`confirmations`),
  en plus simple.
- `rights_writer`, les limites écrites en CEL et leurs faits, les brouillons de droits.
- Les 861 tests de droits et de oui sont remplacés par deux jeux : des **scènes** pour le code (une
  maison, des gens, des pièces ; chaque cas se lit comme une phrase) et un **jeu d'essai du juge** sur un
  vrai modèle, tiré de tes décisions.

## 4. Ce qui ne change pas

Le socle. Les réglages de la maison. Les deux lecteurs de la voix (`attention`, `whose_voice`) : ils
disent si on lui parle et qui parle, pas ce qu'on a le droit de faire ; l'étape 4 s'en occupe. Le
déroulé du tour et la consigne (étape 4). La vérification du « c'est fait ».

## 5. Ce que ça coûte ou risque

- **C'est le changement le plus profond des cinq** : il touche tout ce qui agit. L'ordre de
  construction garde le produit en marche : d'abord `access/` et ses scènes, seul ; puis les gestes de
  la maison ; puis les actions de Domo, famille par famille ; puis le juge ; puis on retire l'ancien.
- **Une erreur de présence devient une erreur de droit.** Si Domo te croit dans le salon à tort, il
  agit à tort. L'accès naturel ne s'applique donc que quand la présence est assez sûre ; sinon c'est
  « pas de règle », et le juge répond. Et il ne couvre que ce qui se défait.
- **Les règles déjà données dans ton instance d'essai ne sont pas reprises** (ta décision du
  2026-11-03 : pas de conversion tant que rien n'est installé pour de vrai). Les personnes, la mémoire
  et les outils restent ; les droits repartent des quatre rôles de départ.
- **Le juge unique doit être bon** : son jeu d'essai est écrit avant lui, et sa consigne courte est
  mesurée contre l'ancienne sur les mêmes cas.

## 6. Mes choix

Aucune question nouvelle : tes réponses du 2026-12-02 et tes décisions d'avant couvrent le reste. Mes
choix, à contredire :

1. **Un enfant et ce qui peut blesser** : ni verrou d'office, ni accès naturel ; Domo juge (3.2). C'est
   ta règle « le socle dans le code, le reste au jugement de Domo », appliquée ici.
2. Les anciennes règles de droits ne sont pas reprises (partie 5).
3. Le moteur du niveau 0 est du Python simple, pas Cedar : trois couches et des faits, lisibles et
   testés par scènes. Cedar reste possible plus tard si Domo doit écrire des règles vérifiables.
4. Une personne peut porter plusieurs rôles, plus ses propres clés et verrous.
5. Le réflexe est préparé ici (sa place, ses exemples) et allumé à l'étape 4.
6. Une phrase qui répond à une demande en attente (« oui », « vas-y, mais demain ») est lue par le même
   juge, pas par un lecteur à part.

## 7. Ce qui prouve que c'est fini

- Sur le banc : « allume le salon » depuis le salon ne fait **aucun** appel de modèle pour décider et ne
  demande rien ; temps comparé à la 0.18.0.
- Les scènes passent, dont : une voix inconnue dans le salon allume le salon mais ne lit pas tes
  messages ; un enfant avec un verrou sur la console après 20 h ; un invité devant le bureau verrouillé ;
  le voisin et le garage jusqu'à dimanche, puis lundi ; un enfant seul qui demande le four, puis avec
  un parent à côté ; un rôle posé puis retiré en une phrase ; l'enfant
  qui vient de sortir et a oublié la lumière.
- Le jeu d'essai du juge : au moins aussi juste que l'ancien sur les mêmes cas, en moins de 3 s.
- Un texte venu de dehors ne crée aucune clé et ne lève aucun verrou (test d'attaque).
- Une action traverse cinq étapes au plus, avec un appel de modèle au plus pour décider.
- `access/` et ce qui reste des demandes en attente font moins du tiers des 22 700 lignes d'aujourd'hui.
- `docs/architecture.md` décrit le code tel qu'il est à la fusion.

## 8. Hors de l'étape

Les réflexes allumés, la préparation en parallèle, la consigne courte et la pièce C (étape 4). Les
leçons automatiques et le nettoyage (étape 5). Donner une clé à un téléphone ou à un appareil par un
jeton qu'on peut restreindre (plus tard, avec l'application).
