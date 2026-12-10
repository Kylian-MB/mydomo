# Étape 3 : l'accès naturel — conception courte

Date : 2026-12-06, complétée le même jour après la seconde vérification de la restructuration, puis le
2026-12-08 après la relecture de ce qui a été construit (ce qui a changé depuis ton oui est en partie 6),
et le 2026-12-09 à la fusion de la 0.19.0 (partie 9 : ce que la construction a précisé, ce qui n'est pas
construit, ce que les preuves ont donné). Troisième des cinq étapes
(`2026-12-02-analyse-et-projet-de-restructuration.md`, parties 4.1 à 4.4). Taille : grande. Elle part de
`main` après la fusion de l'étape 2 (0.18.0). Version visée : 0.19.0. Branche proposée :
`feat/natural-access`.

## 1. Ce qui change pour toi

- **Un geste de la maison part tout de suite.** Tu es dans le salon, tu dis « allume » : aucun juge,
  aucun oui, aucun appel à un modèle pour décider. Le code le sait en moins d'une milliseconde.
- **À la voix, la pièce suffit.** Pour la lumière du salon, il suffit que la voix vienne du salon :
  n'importe qui là-bas pourrait appuyer sur le mur. Savoir qui parle ne compte plus que pour ce qui est
  personnel (tes messages) ou ce qui demande une clé.
- **Domo ne demande plus que pour une raison qu'on comprend** : la chose est à quelqu'un d'autre, elle
  coûte, elle ne se défait pas, il doute que ce soit bien toi, ou tu lui as dit « demande-moi d'abord ».
- **Donner ou retirer un accès se dit en une phrase.** « Les enfants n'ont plus la console après 20 h »,
  « le voisin peut ouvrir le garage jusqu'à dimanche », « donne-lui le rôle d'ami ».
- **Un verrou que tu poses tient.** Domo ne passe outre que dans une vraie urgence, et te le dit tout de
  suite.
- **Loin de la maison, Domo juge** : un enfant qui vient de sortir et a oublié une lumière est écouté ;
  un inconnu qui demande d'ouvrir la porte ne l'est pas.
- **Deux demandes semblables sont jugées pareil** : il n'y a plus qu'un juge.

## 2. Ce qui existe aujourd'hui (mesuré sur la 0.17.2)

- 139 types d'actions, dont les droits tiennent dans une quinzaine d'ensembles écrits dans le code
  (`policy/catalog.py`, 1 800 lignes) : qui peut par défaut, réservé au propriétaire, fermé à Domo…
- Une action traverse une quinzaine d'étapes avant de partir (`conversation/execution.py`, `_handled`),
  dont jusqu'à deux appels au juge.
- Sept tables disent « d'accord d'avance » ou « interdit » : `policy_rights`, `role_accesses`,
  `access_promises`, `owner_directives`, `former_rules_kept`, `standing_agreements`, `action_kinds`.
  Cinq autres portent ce qui en dépend : `roles`, `policy_rights_drafts`, `launch_stops`,
  `confirmations`, `confirmation_steps`.
- Quatre consignes de modèle jugent un oui ou un droit (`yes_judge` 8 Ko et 20 s, `yes_weighing`,
  `exception_at_opening`, `confirm_classifier`), sous deux noms de tâche (`judge`, `intent`), et une
  cinquième écrit les droits à partir de tes mots (`rights_writer`, 15 Ko, 60 s).
- `policy/` et `confirmations/` font 22 700 lignes. 148 fichiers du code les importent (85 seulement
  pour savoir qui demande, `Actor`), et 162 des 271 fichiers de tests du cœur.

L'étape 2 a apporté ce qui manquait : les pièces, les choses, à qui elles sont, la présence.

## 3. Ce qui est construit

### 3.1 Une seule question, posée à un seul endroit

Un module `access/` répond à une question : **« est-ce que Domo le fait maintenant ? »**. Tout ce qui
agit y passe (un appel direct, un geste d'un programme, un déclencheur, une idée de Domo), avec les
mêmes faits :

- **qui** demande (une personne, « quelqu'un » qu'on n'a pas reconnu, ou Domo de lui-même) et à quel
  point c'est sûr ;
- **où** elle est (une pièce, la maison, dehors, inconnu) : la présence de l'étape 2 ;
- **sur quoi** : la ou les choses visées, leur pièce, à qui elles sont ;
- **l'effet** : lit, change et se défait, ne se défait pas, coûte, sort de la maison. Il vient des
  risques que l'opération déclare (déjà là) et du genre de la chose visée (3.7).

### 3.2 Niveau 0 : le code (moins d'une milliseconde)

Une fonction pure, testée seule, qui répond **oui**, **non** ou **pas de règle**. Dans l'ordre :

1. **Le socle** : ce que le code garantit toujours (la liste est en 3.5 et en partie 4).
2. **Les verrous** : posés sur une personne, un rôle, tout le monde, « quelqu'un que Domo ne reconnaît
   pas » ou Domo lui-même, pour une chose, une pièce, un genre de chose ou une action de Domo. Un verrou
   gagne toujours → non. Tes consignes sur les personnes (« plus de nouvelles personnes », « refuse-le »)
   sont lues au même endroit, avant tout jugement, comme aujourd'hui.
   - **Sauf dans une vraie urgence** (ta réponse du 2026-12-06). Quand Domo voit un danger réel pour
     quelqu'un, il le dit en lançant le geste, avec sa raison. Le code n'ouvre pas le verrou de
     lui-même : il passe le cas au juge, qui pèse et prend le chemin le moins dangereux. Si le verrou
     cède, c'est le code qui te prévient tout de suite, et c'est au journal. Juge muet : le verrou
     tient. Le socle, lui, ne cède jamais : un inconnu n'entre pas, un secret n'est pas donné, les
     plafonds de dépense tiennent.
   - **« Demande-moi d'abord »** est un verrou que ton oui ouvre. Le code sait alors à qui demander,
     sans juge. C'est le seul oui que le code impose, parce que c'est ta règle dite exprès.
3. **L'accès naturel** → oui, pour lire ou pour un geste qui se défait, quand :
   - la personne est dans la pièce de la chose, ou la chose est dans une pièce commune et la personne
     est dans la maison ; et la chose se commande à la main (lumière, volet, prise, télé, son) ;
   - ou la chose est à elle (sa chambre, son agenda, ses souvenirs, ses notes), où qu'elle soit.
4. **Les clés** : ce qu'on lui a donné en plus, sur une chose, une pièce, un genre ou une action de
   Domo, avec si besoin une fin, des heures, un montant ou un nombre de fois. → oui. « Elle tient ce qui
   l'ouvre » (la clé de la maison → la porte d'entrée, le code → l'alarme) est une clé comme une autre,
   marquée **sur place** : elle vaut quand la personne est à la maison ou devant, pas à distance (3.6).
   « Ne me demande plus pour ça » est une clé aussi.
   **Ce qui ouvre la maison suit ce qui se passe dans la maison elle-même** (ta réponse du
   2026-12-08 : « peut-être qu'il y a toujours une clé sur le mur dans la maison, alors on part
   du principe qu'il y a accès, si non alors il doit posséder la clé du garage pour ne pas être
   jugé »). Quand la clé pend au mur, ou qu'un bouton à l'intérieur ouvre pour n'importe qui,
   les adultes de la maison y ont accès dès qu'ils sont là : c'est une clé « sur place » sur
   cette chose, tenue par le rôle adulte. Sinon, seul celui qui tient la clé de cette chose
   ouvre sans être jugé. Domo ne le devine pas : tu le lui dis, ou il te le demande la première
   fois que la question se pose, une fois par chose, et il le retient (cette question posée une
   fois n'est pas construite à la 0.19.0 : partie 9.2). Rien n'est donné
   d'office au départ. Pour un enfant ou un invité, cela ne change rien : le juge, qui lit que
   la clé est au mur.
5. Sinon : **pas de règle**, et c'est le jugement qui répond (3.4).

Ce qui coûte, ne se défait pas ou touche la chose d'un autre n'est jamais « naturel » : il faut une clé,
ou le jugement. **Pour un enfant**, ce qui peut blesser ou ouvrir la maison (le four, un radiateur
d'appoint, le chauffe-eau ; la porte d'entrée, le garage, l'alarme) n'est pas naturel non plus : pas de verrou posé d'office, mais « pas de
règle », donc Domo juge avec le contexte (son âge, un adulte à côté, l'heure). Un parent peut poser un
verrou ou donner une clé pour ne plus qu'il juge.

**Quand des mots de dehors sont dans le tour.** Depuis la 0.18.0, tout regard qui rend des choses
marque le tour : l'identifiant, le genre, l'état et le nom qu'un outil a écrits sont ses mots, pas
ceux d'une personne (`tools/world_tools.py`, `ToolContext.outside_text`). Presque tout tour de la
maison où Domo regarde avant d'agir est donc marqué. Le code ne peut pas savoir si ces mots ont
poussé le geste ; il sépare ce qu'ils pourraient obtenir :

- **l'accès naturel tient** : un geste qui se défait sur une chose qui se commande à la main, dans
  la pièce de la personne ou une pièce commune, part sans juge, marque ou pas. Le pire qu'un texte
  puisse obtenir est ce que n'importe qui dans la pièce fait à la main et défait ;
- **une clé ne suffit plus seule pour le reste** : ce qui peut blesser ou ouvrir, ce qui coûte, ce
  qui ne se défait pas, la chose de quelqu'un d'autre. Si des mots de dehors sont venus avant le
  geste dans le tour, le niveau 0 répond « pas de règle » : le juge compare le geste aux mots de la
  personne, et son dossier dit d'où venaient les autres. Un nom d'appareil qui dit « ouvre la
  porte » n'ouvre donc pas la porte de celui qui en tient la clé et parlait d'autre chose ;
- un verrou, lui, tient toujours, et « demande-moi d'abord » demande toujours ;
- ce qui peut blesser n'est plus naturel non plus dans un tour marqué, même pour un adulte reconnu
  qui parle dans la pièce : le juge répond. Sinon un texte pourrait obtenir le four.

Le tour n'est marqué qu'à partir du premier regard ou du premier lancement d'un outil qui sort :
« ouvre le garage » dit et fait sans rien avant part par la clé, sans juge ; dans « éteins le salon
et ouvre le garage », le garage passe par le juge.

**La marque vaut pour un tour.** Ce qu'un regard a rendu reste dans l'historique de la conversation,
et au tour suivant une clé décide de nouveau seule : la personne a parlé à nouveau, et c'est à ses
mots du moment que le geste répond. Un texte lu au tour d'avant peut donc encore peser sur le modèle.
C'est une limite connue, gardée pour que la clé serve à quelque chose ; ce qui est sensible sans clé
passe de toute façon par le juge.

**Deux voix à ne pas confondre.**

- **Une voix inconnue** : personne que la maison connaît (le chemin de l'inconnu, 3.8). Pour elle :
  - ce qui se commande à la main dans la pièce où elle est → oui (l'accès naturel) ;
  - ce qui ouvre la maison (la porte d'entrée, le garage, l'alarme) → **non, par le code, sans juge** :
    c'est le socle, « un inconnu n'entre pas » (décision 0020) ;
  - tout autre geste de la maison (ce qui peut blesser sans ouvrir, comme le four ; ce qui coûte ; ce
    qui ne se défait pas ; la chose de quelqu'un) → pas de règle, et Domo juge. Aucune clé ne peut
    exister pour une voix inconnue : ce n'est pas un refus du socle, c'est le jugement.
- **Une voix pas sûre** : sans doute quelqu'un de connu, mais Domo doute de qui. Ce n'est pas un
  inconnu, et « un inconnu n'entre pas » ne la vise pas. Un geste naturel part comme pour tout le
  monde. Pour ce qui tient à la personne qu'elle semble être (une clé à elle, une chose à elle, la
  porte) : pas de règle, le juge avec le doute dans son dossier, puis une preuve si la chose est
  sensible.

**Une condition dite en mots** (« sauf si sa mère est là »). Ce que le code sait vérifier, Domo l'écrit
en clair quand il pose la clé ou le verrou : une fin, des heures, un montant, un nombre de fois, « quand
telle personne est dans la pièce ou dans la maison ». Le reste est gardé en mots, et seul le juge le
lit : une clé avec des mots n'est pas un oui du code (pas de règle, le juge lit les mots) ; un verrou
avec des mots tient, sauf si le juge dit que l'exception est remplie. Juge muet : pas de clé, et le
verrou tient.

### 3.3 Les actions de Domo lui-même

Les 139 types ne sont pas des gestes de la maison (créer une personne, changer un réglage, garder un
souvenir…). Ils suivent la même règle, avec une seule déclaration par action au lieu de la quinzaine
d'ensembles : **son effet** et **à qui est ce qu'elle touche** :

- à la personne (ses souvenirs, ses notes, son nom pour Domo, ses moyens de preuve) → accès naturel ;
- à la maison (les personnes, les rôles, les réglages) → une clé, que le rôle donne ; sinon pas de
  règle ;
- à quelqu'un d'autre → jamais naturel : une clé de lui, sinon le juge. Rien n'impose de demander :
  éteindre la lumière oubliée dans la chambre de ton fils se juge, lire ses messages aussi. Si le juge
  dit « demande », c'est à lui que la question est posée (3.4) ;
- à Domo (ses outils, sa mémoire, ses modèles) → Domo juge.

**Domo est un sujet comme un autre.** « Ne touche jamais au chauffage de toi-même » est un verrou posé
sur Domo ; « tu peux commander ce qui manque, jusqu'à tel montant par mois » est une clé donnée à Domo.
C'est ta façon de lui interdire ou de lui permettre quelque chose (aujourd'hui
`policy_rights.for_domo`).

Deux listes du code d'aujourd'hui restent, plus courtes, parce qu'elles sont le socle :

- ce que Domo ne fait jamais de lui-même et ne peut pas se donner (`CLOSED_TO_DOMO`, 20 types) : les clés
  des modèles, les plafonds de dépense, la succession et la passation, tes consignes, donner une clé
  directe, lever un verrou qu'il n'a pas posé ;
- ce qui est propre à une personne et ne se fait que dans son tour à elle (`NOT_ON_HIS_OWN`, 17 types :
  sa phrase de preuve, son nom, ses textes) : cela se déduit de la déclaration « à la personne ».

### 3.4 Le jugement : un seul juge, trois verdicts

- Quand le code n'a pas de règle, **un** appel à un modèle répond : **fais**, **demande** ou **ne fais
  pas**, avec ce sur quoi porte le doute (la chose, ou qui parle) et une raison d'une ligne. Sa consigne
  tient en quelques principes (moins de 2 Ko au lieu de 8 ; 2,6 Ko à la fusion).
- Les six verdicts d'aujourd'hui deviennent trois : `do` → fais ; `yes`, `warn`, `explicit_yes` →
  demande ; `proof` → demande, avec le doute sur qui parle ; `do_not` → ne fais pas. « Ça ne se défait
  pas » (`warn`) est dit dans la question, et `memory/told.py` garde comme aujourd'hui que la personne
  le sait : la fois suivante, le juge le lit et ne redemande pas (décision 0004).
- Son dossier est court : la personne, où elle est, ses mots, la chose (sa pièce, à qui elle est),
  l'effet, pourquoi le code n'a pas tranché, les mots d'une clé ou d'un verrou qui comptent, et les
  souvenirs déjà rappelés pour le tour (plus de recherche refaite pour le juge).
- **À qui demander et quelle preuve, c'est le code qui le déduit** : à la personne elle-même pour ce
  qu'elle a demandé ; à celui à qui la chose appartient ; pour une chose de la maison, à toi ou à un
  adulte qui en a la clé ; à celui qui a posé un « demande-moi d'abord ». Une preuve quand le doute
  porte sur qui parle et que la chose est sensible.
- **Le même juge lit aussi**, avec une ligne du dossier qui dit le cas :
  - une phrase qui répond à une demande en attente (« oui », « vas-y, mais demain ») : à la place de
    `confirm_classifier`. Le oui vient toujours des mots de la personne, jamais du modèle qui lui
    parle ;
  - le oui d'un adulte autre que toi, avant que la chose parte (décision 0017) : à la place de
    `yes_weighing`. Juge muet : le oui reste tenu et il est repesé, comme aujourd'hui ;
  - un lien d'invitation ouvert alors qu'une de tes consignes l'arrête « sauf… » : à la place de
    `exception_at_opening`. Juge muet : le lien reste arrêté et tu es prévenu, comme aujourd'hui.
- **S'il ne répond pas à temps (3 s)**, ta réponse du 2026-12-06 : ce qui se défait, ne coûte rien et
  n'est pas à quelqu'un d'autre part tout de suite ; pour le reste, Domo demande. Mes choix pour les
  cas voisins : une idée de Domo suit ta réponse quand rien n'est venu de dehors dans le tour ; avec
  des mots de dehors, elle n'est pas faite (il y revient à son prochain réveil), parce qu'un texte
  a pu la lui souffler ; si le doute porte sur qui parle, il demande une preuve. Ce qui peut blesser ou ouvrir
  est demandé, avec ou sans mots venus de dehors : c'est plus strict que ta réponse, pour qu'un
  enfant seul n'obtienne pas le four parce que le juge s'est tu. Un fait qui donne un droit (3.7)
  n'est jamais écrit sur un juge muet : il est demandé. Un verrou dit en mots tient, et la question
  va à celui qui l'a posé. Pour tout le reste, ta réponse tient, même dans un tour qui porte des
  mots de dehors (sinon elle ne vaudrait presque jamais dans la maison : tout regard marque le
  tour). À la 0.18.0, un juge muet demande un oui pour tout geste d'un tour marqué
  (`confirmations/judge.py`, `fallback`) : c'est ce que cette règle remplace.
- **Le réflexe (niveau 1) n'est pas allumé à cette étape.** Sa place est prête, et chaque verdict du
  juge est gardé avec ce qui s'est passé ensuite (défait, corrigé, rien) : ce sont les exemples dont le
  petit modèle apprendra à l'étape 4.

### 3.5 Les rôles, les clés et les verrous

- **Les mots.** Dans le code, « clé » désigne déjà la clé d'un modèle (`key_add`, `key_share`,
  `keys_house`, `key_newcomers`), et le README appelle « clés d'accès » les passkeys. La clé de cette
  conception s'appelle donc `grant` dans le code : tables `access_grants` et `access_locks`. Le champ
  `locked` des tables du monde (étape 2 : ce qu'un `sync` ne doit pas récrire) n'est pas un verrou ;
  il change de nom à cette étape.
- **Un rôle est un ensemble de clés et de verrous qui porte un nom.** Les quatre rôles d'aujourd'hui
  deviennent quatre ensembles de départ, rangés dans la table `roles` (elle existe déjà pour les rôles
  que Domo crée) et plus dans le code. Une personne peut en porter plusieurs (à la 0.19.0, un seul
  rôle créé à la fois : partie 9.2). « Propriétaire » n'est pas
  un rôle qu'on pose : il n'y en a qu'un, et il se transmet par la succession (socle).
- **Ce qu'un rôle ne porte jamais.** Aujourd'hui, 49 types sont fermés à un rôle que Domo crée
  (`ROLE_CEILING` : une liste de ce qu'il ne peut pas tenir, pas un maximum). La liste raccourcit mais
  reste dans le code, parce que c'est « qui a le droit » (décision 0005) : ce qui n'est qu'à toi (les
  quatorze types réservés au propriétaire : tes règles, la succession, le niveau des modèles, le nom de
  Domo pour la maison, partager un compte), les clés des modèles et les plafonds, et le pouvoir de
  donner une clé directe sur la maison. Inviter ou faire revenir quelqu'un n'est dans aucun rôle, comme
  aujourd'hui : un adulte le demande, Domo juge et invite en son nom (décision 0031).
- **Qui donne une clé** : celui à qui la chose appartient, sur sa chose ; toi seul sur ce qui est à la
  maison. Domo donne des accès **par des rôles seulement** (un rôle pour une seule personne est
  possible : décision 0031), et jamais sur le socle.
- **Qui pose un verrou** : toi sur n'importe qui ; un adulte de la maison sur un enfant ; chacun sur ce
  qui est à lui (« personne dans ma chambre ») ; Domo s'il le juge nécessaire. Chacun lève les siens ;
  toi, tous.
- **Le ménage des rôles.** Un rôle que Domo a créé et que plus personne ne porte est retiré, après sept
  jours s'il n'a jamais servi (comme aujourd'hui). Jamais un rôle de départ, ni un rôle préparé pour
  quelqu'un d'attendu (une invitation ou une promesse d'accès en cours).
- Domo les écrit lui-même, par des outils simples : `access_give`, `access_withdraw`, `lock_set`,
  `lock_lift`, et les outils de rôles qui existent (`role_create`, `role_change`, `role_delete`,
  `roles_look`, `household_change_role`). Plus de modèle à part pour traduire tes phrases en droits.
- Un contenu venu de dehors ne peut ni créer une clé ni lever un verrou : ces outils ne partent que dans
  le tour d'une personne qui en a le droit, ou sur une idée de Domo passée par le juge.

### 3.6 Loin de la maison

Dehors, l'accès naturel ne donne que ce qui est à soi, et une clé « sur place » ne vaut pas. Pour une
chose de la maison : un verrou → non ; une clé donnée exprès pour ça → oui ; sinon le juge, avec le
contexte (depuis quand elle est partie, qui est parti en même temps, ce qu'elle demande). C'est ta
réponse du 2026-12-02 (décision 0024).

### 3.7 Les faits qui donnent un droit

L'étape 2 range le monde ; à partir d'ici, quelques-uns de ses faits ouvrent des droits. Chacun a donc
une règle sur qui peut l'écrire. Rien ici ne suppose Home Assistant : la maison peut être branchée par
lui, ou appareil par appareil par des outils que Domo construit (décision 0033).

| Le fait | Ce qu'il ouvre | Qui peut l'écrire |
|---|---|---|
| la pièce d'une chose | l'accès naturel de ceux qui sont dans la pièce | l'outil qui commande la chose, la première fois qu'il la range ; ensuite toi, un adulte de la maison, ou Domo par son jugement. Aucun outil ne déplace une chose qu'une personne a rangée |
| à qui est une chose, à qui est une pièce | l'accès de partout, donner une clé, poser un verrou | jamais un outil : toi, ou Domo par son jugement (« la lampe de sa chambre »). Sans rien de dit : à la maison, et une pièce est commune |
| « se commande à la main », « peut blesser ou ouvrir » | ce qui est naturel, et pour qui | une valeur de départ par genre de chose, dans le code : peut blesser, le four, le radiateur d'appoint, le chauffe-eau ; peut ouvrir, la serrure, la porte de garage, l'alarme. Un thermostat n'y est pas : le régler est le geste de n'importe qui devant le mur. Cette liste n'est qu'un départ : Domo y ajoute seul, chose par chose (« cette prise alimente le radiateur », « cette armoire garde les couteaux ») ou pour tout un genre, et toi aussi. En retirer donne un droit, et se décide comme tel (plus bas : « La liste de ce qui peut blesser est à Domo ») ; une source ne peut pas la relâcher en changeant le genre d'une chose connue |
| où est une personne | l'accès naturel | seulement une source qui perçoit : le micro placé qui vient d'entendre la phrase, ou une chose qui perçoit (un capteur, un téléphone suivi), par l'outil qui la commande, quel qu'il soit. « On m'a dit qu'il est là » (`told`) ne donne jamais l'accès naturel : c'est du contexte pour le juge. Un outil n'écrit une présence que pour ses propres choses, jamais « entendu par un micro » ni « on me l'a dit » |
| la pièce d'un micro | l'accès naturel de qui parle là | dite à Domo par une personne de la maison. L'identifiant du micro devient un secret que le cœur donne à ce navigateur-là, et plus un nom que la page choisit ; un micro que personne n'a placé n'a pas de pièce |
| « enfant », et l'âge | qui peut lui poser un verrou, ce qui est naturel pour lui | toi, un adulte de la maison, ou Domo par son jugement ; jamais le seul mot de l'enfant (comme aujourd'hui) |

- **Assez sûr.** Depuis l'étape 2, une présence qu'un outil écrit ne dépasse jamais 0,75, sous le seuil
  « sûr » du monde (`CONFIDENT`, 0,8) : un outil peut avoir lu un contenu de dehors. Une voix reconnue à
  un micro placé vaut 0,9. D'où deux niveaux :
  - une présence perçue par une chose (0,75 au plus) suffit pour l'accès naturel aux choses qui se
    commandent à la main et se défont ;
  - une clé « sur place » (la porte, l'alarme) et tout ce qui peut blesser ou ouvrir demandent une
    présence sûre : la phrase entendue par un micro placé, ou le juge.
  En dessous, ou sans source qui perçoit : pas de règle.
- **Quand une présence cesse de compter.** À l'étape 2, une présence ne finit que si une autre la
  remplace ou si le capteur dit « plus personne » : un capteur muet, tombé en panne ou retiré laisse
  quelqu'un « dans le salon » pour toujours. Pour ouvrir un droit, une présence doit être fraîche :
  - celle d'un micro vaut pour la phrase qu'il vient d'entendre, et pour le tour ;
  - celle d'une chose vaut tant que cette chose est en vie (ni retirée, ni « indisponible ») et que sa
    dernière lecture a moins d'un quart d'heure (une valeur de départ, que Domo règle). La dernière
    lecture n'est pas le dernier changement : un téléphone « à la maison » depuis deux heures est
    toujours là. Une chose est tenue pour lue tant que l'écoute de son outil est ouverte, et sinon à
    son dernier rangement ; le quart d'heure court donc depuis la coupure de l'écoute, ou depuis le
    dernier rangement pour un outil qui n'écoute pas ;
  - une source plus sûre qui dit « ailleurs » y met fin tout de suite.
  Une présence trop vieille n'est pas effacée : elle ne donne plus l'accès naturel, et le juge la lit
  comme un indice (« vu dans le salon il y a quarante minutes »).
- **À la voix**, la phrase entendue par un micro placé met la demande dans cette pièce, qui que ce soit
  qui parle. **Un message écrit n'a pas de pièce** : il vaut ce que la présence dit de la personne (« à
  la maison » → les choses des pièces communes) ; sans présence connue, pas de règle.
- **L'effet d'un geste se lit chose par chose.** À l'étape 2, un geste de `home` déclare « physique »
  pour toute chose : une serrure et une lumière sont jugées pareil, « déverrouille » sans cible vise
  toutes les serrures, et un geste nommé à la main (un service et des identifiants) part tel quel.
  Ici, chaque chose visée passe par `access/` avec son genre et le geste demandé ; une chose que le
  monde ne connaît pas n'a pas d'accès naturel. Cela vaut quel que soit le chemin : un appel direct,
  un geste d'un programme, un outil qu'un programme lance, un déclencheur. Un lancement porte les
  choses que ses arguments nomment ; un geste de la maison dont on ne connaît pas les choses n'est
  jamais naturel. Un geste sur une pièce ou sur toute la maison porte les choses auxquelles ce
  geste s'applique, pas tout ce qui s'y trouve : « allume le salon » ne porte ni la serrure ni
  le chauffe-eau qui s'y trouvent. Et pour toi, ce qui ne peut ni blesser ni ouvrir part sans
  présence et sans juge, tapé ou dit : la présence sûre ne te manque que pour le reste. À la 0.18.0, un geste sur plusieurs choses est jugé
  pour l'outil, et ce que la maison a appris sur chacune est lu quand même (`ruled_things`) : c'est
  l'attente que cette étape remplace.
- **La liste de ce qui peut blesser est à Domo** (ta demande du 2026-12-08 : « il y a énormément de
  possibilités, comme par exemple une armoire avec serrure automatique qui possède des objets
  coupants »). Le code ne peut pas connaître tout ce qui blesse dans une maison : il donne un départ,
  Domo fait le reste.
  - **Ajouter est libre.** Domo marque une chose « peut blesser » ou « peut ouvrir » dès qu'il
    l'apprend : par son nom ou sa pièce, par ce qu'une personne lui dit (« attention, les couteaux
    sont là »), par ce qu'il lit quand un outil range des choses. Il n'attend ni un oui ni le juge,
    même quand le juge se tait, même dans un tour qui porte des mots de dehors : le pire qu'un
    texte obtienne ainsi est une question de plus, et Domo retire la marque quand on lui dit
    qu'elle est de trop. Retirer « se commande à la main » est libre de la même façon. (Construit
    ainsi à la fusion ; les mots du « pourquoi », eux, ne sont pas toujours écrits : partie 9.1.)
  - **Un genre entier.** Domo peut marquer un genre (« tout ce qui est une trancheuse »), y compris
    un genre que seul un outil qu'il a construit connaît : la marque vaut pour les choses déjà là
    et pour celles qui arriveront. La marque propre d'une chose l'emporte sur celle de son genre,
    et celle que Domo a donnée à un genre sur celle du code.
  - **Pourquoi.** Avec la marque, Domo garde quelques mots (« garde les couteaux », « alimente la
    scie ») : le juge les lit dans son dossier, comme une donnée, et ne pèse pas une armoire à
    couteaux comme un four.
  - **Retirer donne un droit.** Rendre une chose moins dangereuse (retirer la marque, passer de
    « ouvre » à « blesse », dire « se commande à la main ») reste décidé comme un fait qui donne un
    droit : fait tout de suite quand tu le demandes, jugé sinon, jamais écrit quand le juge se
    tait. Un genre que Domo a marqué lui-même se retire ainsi ; un genre de la liste de départ ne
    se retire pas en bloc, seulement chose par chose (« cette serrure est celle du placard à
    jeux »).
  - **Domo le sait.** La description de l'outil qui corrige le monde lui dit à quoi servent les
    deux marques et lui donne la question à se poser, pas une liste : « fait pour la mauvaise
    personne ou au mauvais moment, est-ce que cela peut blesser quelqu'un, ou donner accès à ce
    qui blesse ? ». Quand il ne sait pas ce qu'une prise alimente ou ce qu'une armoire contient,
    c'est lui qui juge s'il le demande.
  - Un outil ne pose toujours aucune marque : il dit un genre, et rien d'autre.
- **Corriger le monde après des mots de dehors.** À la 0.18.0, renommer, déplacer, donner à
  quelqu'un, dire qui est là, placer un micro, ajouter ou retirer un nom dans un tour marqué passe
  par le juge (`conversation/execution.py`, `_world_changed_after_outside_words`). C'est gardé, et
  étendu aux deux marques de cette étape, dans le sens qui relâche : sans cela, un nom d'appareil
  pourrait se déclarer « se commande à la main » et gagner l'accès naturel.
- **Ce que cette étape ajoute au monde** : deux marques par chose (se commande à la main, peut blesser
  ou ouvrir), la marque qu'un genre a reçue de Domo ou de toi, quelques mots de pourquoi, à qui est
  une pièce, de quoi savoir quand une chose a été lue pour la dernière fois, et
  rien d'autre. « Depuis quand elle est partie » et « avec qui » se
  lisent dans les présences fermées, que l'étape 2 garde déjà.

### 3.8 Ce que devient chaque usage de l'ancien système

| Aujourd'hui | À cette étape |
|---|---|
| **Les suites d'actions** (décision 0008 ; `confirmations/chain.py`, `steps.py`, `replan.py`, `arrivals.py`, `tools/chain.py`, `confirmation_steps`, `ChainBasis`) | Gardées. Chaque geste passe par `access/` à son tour, avec les faits du moment où tu as demandé : qui, où tu étais, tes clés (`ChainBasis` garde cela au lieu du rôle). Si un geste au moins est « pas de règle », le juge voit la suite entière une seule fois : une demande, un oui. Un verrou posé entre-temps gagne |
| **Un programme en cours** (`policy/program.py`, `madetools/means.py`) | Chaque geste : le niveau 0. « Pas de règle » dans le tour d'une personne → le juge, une fois par programme et par genre de geste. « Demande » → le lancement s'arrête comme aujourd'hui (`launch_stops`) : Domo demande avec ses mots, le oui relance une fois |
| **Un déclencheur, `domo.later`** (personne n'est là ; `madetools/triggers.py`, `launch.py`) | Le droit se juge **quand on pose le déclencheur**, dans le tour de celui qui le pose ou sur l'idée de Domo. Un lancement qui ne dit pas sur quoi il agit : si l'outil tient des choses dans le monde, aucune clé ne peut le couvrir (un verrou sur une chose ne serait pas lu), il n'est pas posé et Domo sait pourquoi, et mieux, un tel outil n'est pas construit ; si l'outil ne tient aucune chose (il commande son propre appareil, un arrosage), rien n'est caché : il est jugé quand on le pose, comme un geste sans règle, et garde une clé sur cette opération. Un déclencheur posé qui ne pourra jamais partir est dit au moment où on le pose. Le déclencheur garde alors une clé à lui : cette opération, ces choses, pour cette personne. À chaque départ : le niveau 0 seul, aucun modèle (la promesse de l'étape 2 tient). Un verrou posé depuis gagne. Si la clé ne couvre plus, rien ne part et Domo est réveillé une fois, comme aujourd'hui. Cela vaut pour le déclencheur `event` de l'étape 2 : un lancement né d'un événement peut aujourd'hui commencer n'importe quelle opération de son outil, un geste compris, au nom de la maison ; ici, chaque opération qu'il commence passe par le niveau 0 avec la clé du déclencheur, et celle que la clé ne couvre pas ne part pas |
| **Les accords permanents** (`standing_agreements`, `madetools/yes.py`) | Des clés avec un montant, un nombre de fois, des jours |
| **Les droits de Domo** (`for_domo`, `CLOSED_TO_DOMO`, `DOMO_NOT_BY_DEFAULT`, `NOT_ON_HIS_OWN`) | 3.3 |
| **Une voix inconnue** (`policy/barrier.py` règle 1, `channels/voice/stranger.py`, `prompts/stranger.md`) | Personne que la maison connaît. Le chemin de l'inconnu reste : rien sur la maison, aucun nom, un mot laissé à la personne de la page. Il gagne un seul outil : un geste de la maison, décidé comme « quelqu'un, dans telle pièce » (3.2). Naturel pour ce qui se commande à la main dans cette pièce ; ce qui ouvre la maison : non, par le code (socle) ; tout autre geste (ce qui peut blesser, coûte, ne se défait pas, la chose de quelqu'un) : pas de règle, le juge. Rien d'autre ne lui est proposé : ni lire, ni acheter, ni régler. Un micro sans pièce : aucun geste, comme aujourd'hui |
| **Une voix pas sûre** (`barrier.py` règle 6, `judge_identity`, réglage `voice.ordinary_when_unsure`) | Sans doute quelqu'un de connu, mais Domo doute de qui : ce n'est pas un inconnu (3.2). Pour un geste naturel, qui parle ne compte plus. Pour ce qui tient à la personne (une clé à elle, une chose à elle, la porte), le doute donne « pas de règle » : le juge, puis une preuve si la chose est sensible. Le réglage disparaît ; qui veut plus strict pose un verrou sur « quelqu'un que Domo ne reconnaît pas » |
| **L'ouverture d'un lien** (`household/opening.py`), **le oui d'un autre adulte** (`confirmations/weighing.py`, `weighed_again.py`) | Lus par le juge unique (3.4) |
| **Les routes des clients** (`/confirmations/{id}/approve`, `refuse`, `proof/options`, `prove`, et celle de l'API) | Gardées telles quelles : la page et `domo-talk` ne changent pas |
| **Les cartes** (`texts/cards.py`, `card_heads.py`, table `card_texts`) | Gardées : une demande en attente a toujours sa carte, écrite pour son lecteur |
| **Les noms de tâches** (`llm/tasks.py`, contrainte de `model_calls`) | `judge` reste, avec une seule consigne ; `intent` et `rights_writer` sortent de la liste. La contrainte garde les anciens noms pour les appels déjà comptés |
| **Les faux modèles des tests** (ils reconnaissent chaque juge à la première ligne de sa consigne) | Ils reconnaissent un seul juge ; les faux lecteurs à part sont retirés |
| **CEL** (`policy/limits.py`, `policy/facts.py`, colonnes `limit_expression` et `judge_question`, la dépendance) | Retiré. Ses deux usages : « inviter : te demander d'abord » (`owner_first`) devient un verrou « demande-moi d'abord » sur inviter ; une limite sur ce que les outils déclarent dépenser devient une clé ou un verrou avec un montant, compté par le code |
| **Ce que le code fixe pour un enfant** (l'ensemble fermé du rôle enfant dans `policy/rights.py`, `adults_only`, `ADULT_AGREES_FOR_A_CHILD`, `who_agrees.py`, les comptes de service dans `tools/outward_tools.py`) | Retiré (ta réponse du 2026-12-06, décision 0030) : Domo juge, avec l'âge. Restent deux faits, qui ne sont pas des protections : « enfant » ne se lève pas sur le seul mot de l'enfant (3.7), et pour une chose de la maison le oui vient de toi ou d'un adulte (3.4) |

### 3.9 Ce qui disparaît, ce qui reste, ce qui change de place

Le code :

| Aujourd'hui | À cette étape |
|---|---|
| `policy/barrier.py`, `decision.py`, `rights.py`, `rights_drafts.py`, `rights_writer.py`, `limits.py`, `facts.py`, `asks.py`, `program.py` ; `confirmations/judge.py`, `case.py`, `weighing.py`, `intent.py`, `who_agrees.py` | Remplacés par `access/` : le niveau 0, les clés, les verrous, les rôles, le juge et son dossier |
| `policy/roles.py` (`Actor`, `domo_actor`) | Gardé, dans `access/` : c'est « qui demande ». 85 fichiers changent une ligne d'import, pas leur usage |
| `policy/actions.py` (`DescribedAction`), `policy/subjects.py` (`thing:<id>`, `tool:<nom>`, à qui est la chose, ce qu'une action défait), `Risks` et la liste des types de `policy/catalog.py`, `policy/open_catalog.py` | Gardés, allégés : une déclaration par type (son effet, à qui est ce qu'elle touche) |
| `policy/settings.py` (les réglages de la maison), `policy/key_forms.py` (les formulaires des clés de modèles) | Ne sont pas des droits : déplacés tels quels, hors du compte |
| le reste de `confirmations/` (les demandes en attente, les suites, les routes, les descriptions pour les cartes) | Gardé, en plus simple |

Les tables :

| Aujourd'hui | À cette étape |
|---|---|
| `policy_rights` (dont `for_domo`, `ask`, `ask_when`, `limit_expression`, `judge_question`) | `access_grants` et `access_locks` ; les mots de celui qui a posé la règle restent sur la ligne |
| `role_accesses` | les clés et les verrous d'un rôle, dans les deux mêmes tables |
| `roles` ; `persons.role`, `persons.made_role_id` | `roles` gardée, avec les rôles de départ ; un lien `person_roles` (plusieurs rôles par personne) |
| `standing_agreements` | des clés |
| `policy_rights_drafts` | retirée |
| `action_kinds` | gardée : les risques d'un outil de Domo, pas des droits ; sa colonne `default_roles` part |
| `owner_directives` | gardée : des consignes sur des personnes, pas sur des choses |
| `access_promises` | gardée : un accès promis avant que la fiche existe ; elle nomme un rôle |
| `former_rules_kept`, les colonnes `forgotten_name` | gardées (décisions 0009 et 0018) ; `forgotten_name` passe sur les clés et les verrous |
| `launch_stops`, `confirmations`, `confirmation_steps`, `persons.is_child` | gardées ; `confirmations` perd les colonnes des verdicts et de la pesée qui ne servent plus |

Les tests : les fichiers écrits pour les droits, les rôles, le juge et les oui (environ 1 170 tests)
sont remplacés par deux jeux : des **scènes** pour le code (une maison, des gens, des pièces ; chaque cas
se lit comme une phrase) et un **jeu d'essai du juge** sur un vrai modèle, tiré de tes décisions. Les
autres fichiers de tests qui importent `policy` ou `confirmations` gardent leurs cas ; leurs imports
suivent.

### 3.10 Le passage

Rien n'est installé pour de vrai (décision 0032) : aucune donnée de droits n'est convertie. Dans
l'ordre, en une seule version :

1. les nouvelles tables et les quatre rôles de départ sont créés ; chaque personne reçoit le rôle de
   départ de son rôle d'aujourd'hui ;
2. un rôle que Domo avait créé garde son nom et ceux qui le portent, et repart sans contenu : Domo le
   remplit à nouveau ; une invitation ou une promesse d'accès en cours garde le nom de son rôle ;
3. les demandes en attente, les suites en cours, les arrêts de lancement et les accords permanents sont
   fermés (« expiré ») ; les déclencheurs restent, et Domo est réveillé une fois pour leur redonner leur
   clé ;
4. tes consignes sur les personnes et les règles gardées d'un ancien propriétaire restent telles
   quelles ; les réglages liés à ce qui part (`rights_writer.seconds`, `voice.ordinary_when_unsure`)
   sont retirés ;
5. le journal n'est pas récrit : ses anciennes lignes gardent leurs anciens noms d'actions ;
6. les anciennes tables sont retirées en dernier, dans la même version, une fois que plus rien ne les
   lit.

## 4. Ce qui ne change pas

Le socle : le cœur sans réseau, les secrets jamais montrés, le code de Domo jamais lancé dans le cœur,
le contenu de dehors traité comme une donnée, le journal, les plafonds de dépense, un inconnu qui
n'entre pas, les preuves vérifiées par le code, un seul propriétaire et sa succession, tes consignes et
tes verrous avant tout jugement, un programme qui ne crée jamais de personne et ne parle jamais à
quelqu'un (il ne peut demander que les actions d'une liste fermée). Les réglages de la maison. Les deux lecteurs de la voix (`attention`,
`whose_voice`) : ils disent si on lui parle et qui parle, pas ce qu'on a le droit de faire ; l'étape 4
s'en occupe. Le déroulé du tour et la consigne (étape 4). La vérification du « c'est fait ».

Cette vérification lit des faits qui vivent aujourd'hui dans ce que l'étape déplace, et qui ne sont
pas des droits : ils suivent, avec leurs tests (`test_done_gap.py`, `test_madetools_means.py`).

- Les marques d'un lancement sur sa carte (`policy/facts.py` : `left_nothing`, `kept_own`,
  `effect_unknown`) : il n'a rien atteint, il n'a fait que ranger chez lui (sa base, le monde), ou
  son issue est inconnue.
- « Une sortie faite sous une opération qui ne déclare aucun risque n'est pas un geste »
  (`madetools/means.py`, `_reaches`) : avec une déclaration d'effet par opération, c'est « une
  opération dont l'effet est de lire ».
- Le plancher des risques d'une sortie (`madetools/risks.py`, `minimum_risks`) marque « ne se défait
  pas » toute écriture faite avec un compte, et personne ne lit cette marque à la 0.18.0. Ici
  l'effet se lit sur la chose visée (3.7) : le plancher ne garde que ce que le code peut voir seul
  (ça sort de la maison, ça coûte).

## 5. Ce que ça coûte ou risque

- **C'est le changement le plus profond des cinq** : il touche tout ce qui agit. L'ordre de
  construction garde le produit en marche : d'abord `access/` et ses scènes, seul ; puis les gestes de
  la maison ; puis les actions de Domo, famille par famille ; puis le juge ; puis les suites, les
  programmes et les déclencheurs ; puis on retire l'ancien.
- **Une erreur de présence devient une erreur de droit.** Si Domo te croit dans le salon à tort, il
  agit à tort. D'où 3.7 : seules les sources qui perçoivent comptent, et l'accès naturel ne couvre que
  ce qui se défait. Reste une limite connue : un ordinateur dont le micro a été placé dans le salon,
  puis emporté ailleurs, parle encore « du salon » tant que personne ne le dit à Domo.
- **Une clé ne dispense pas toujours du juge.** En pratique Domo regarde avant d'agir : le regard sur
  le monde est son premier chemin pour trouver une chose. « Ouvre le garage » dit par quelqu'un qui en
  tient la clé viendra donc le plus souvent après un regard dans le même tour, et passera par le
  juge (3.2) : un appel, 3 s au pire, pour ce qui peut blesser ou ouvrir, coûte, ne se défait pas ou
  est à quelqu'un d'autre, chaque fois qu'il a regardé d'abord. « Dit et fait sans rien avant » sera
  le cas rare. Les gestes de l'accès naturel n'ont pas ce coût. L'étape 4 en hérite : c'est là que le
  réflexe peut le réduire.
  - **Point ouvert, pas une règle** : laisser la clé décider quand la chose visée est celle que la
    personne a nommée. Le code peut retrouver la cible dans ses mots à elle, avec le comparateur du
    monde, et savoir ainsi que ce n'est pas un texte qui l'a choisie. Il ne sait pas lire le sens du
    geste (« ferme » ou « ouvre »), et l'état d'une chose rendu par le regard reste un texte de
    dehors. À trancher sur la mesure de la partie 7, avec le réflexe de l'étape 4.
- **Qui écrit n'a pas de présence sûre.** Seule la phrase entendue par un micro placé est sûre (3.7).
  Toi compris : « ouvre le garage » écrit passe par le juge à chaque fois, sauf si tu te donnes une
  clé qui n'est pas « sur place ». Et un adulte qui écrit sans présence connue paie un appel au juge
  même pour une lampe. L'étape 4 en hérite.
- **Les règles déjà données dans ton instance d'essai ne sont pas reprises** (3.10). Les personnes, la
  mémoire et les outils restent ; les droits repartent des quatre rôles de départ.
- **Une marque posée à tort coûte des questions.** Domo ajoute seul à la liste de ce qui peut
  blesser (3.7) : s'il marque trop, des gestes simples passent par le juge ou par une question.
  Cela se voit et se défait d'une phrase ; l'inverse, une armoire à couteaux ouverte à un enfant,
  ne se défait pas.
- **Le juge unique doit être bon** : son jeu d'essai est écrit avant lui, et sa consigne courte est
  mesurée contre l'ancienne sur les mêmes cas.
- **Le README décrit les droits d'aujourd'hui sur des centaines de lignes** : ses parties sur les
  droits, les oui et les rôles sont récrites dans la même demande de fusion.

## 6. Tes réponses et mes choix

Tes réponses du 2026-12-06 :

1. **Un enfant et ce qui peut blesser** (« un enfant seul dans la cuisine dit "allume le four" ») :
   « Domo juge ». Ni verrou d'office, ni accès naturel (3.2).
2. La conception : « Oui, elle me va ».
3. **Un verrou que tu as posé, Domo peut-il passer outre ?** « Seulement dans une vraie urgence » (3.2).
4. **Le juge ne répond pas en trois secondes** : « Il fait si ça se défait, sinon il demande » (3.4).
   La première version disait « Domo demande » dans tous les cas.
5. **Les autres protections d'un enfant fixées dans le code** : « Domo juge, un enfant de 16ans pourrais
   avoir la maturité et la possibilité d'ajouter un appareil au système par exemple, ou peu avoir une
   carte bancaire a ajouter au système » (3.8). Je n'ai trouvé aucun cas où cette lecture casse.

Ce qui a changé depuis ton oui, après la seconde vérification (rien ne change la direction) :

- ajouté : ce que devient chaque usage de l'ancien système (3.8), ce qui reste du code et des tables
  (3.9), le passage (3.10), les faits qui donnent un droit et qui peut les écrire (3.7) ;
- corrigé : « à quelqu'un d'autre → c'est à lui qu'on demande » était un oui forcé par le code ; c'est
  maintenant le jugement (3.3). « Le plafond de 49 types disparaît » était faux : c'est la liste de ce
  qu'un rôle ne porte jamais, elle raccourcit et reste (3.5). « Sept tables deviennent trois » : trois
  portent les droits, les autres restent pour ce qu'elles sont (3.9). Les outils s'appelaient
  `key_give` et `role_set` : le mot `key` est pris, et les outils de rôles existent déjà (3.5) ;
- la preuve de taille est moins forte et mieux définie (partie 7) : la première comptait comme
  retirables les suites d'actions, les routes des clients et les descriptions des cartes, qui restent.

Ce que la relecture du 2026-12-08 a changé, une fois l'étape construite (rien ne change la
direction) :

- « ce qui chauffe » était trop large : le thermostat avait été rangé avec le four, et « mets le
  chauffage à 20 » passait par le juge presque à chaque fois. La liste de départ est dite en 3.7 ;
- « sa dernière lecture » supposait une heure que le monde ne gardait pas : le quart d'heure courait
  depuis le dernier changement, et une présence qui ne change pas ne donnait plus rien (3.7) ;
- dit en clair : la marque des mots de dehors vaut pour un tour (3.2) ; qui écrit n'a pas de présence
  sûre, toi compris (partie 5) ; l'effet se lit chose par chose quel que soit le chemin, lancement
  par un déclencheur ou par un programme compris (3.7) ;
- le juge muet (3.4, choix 12 et 16).

Mes choix, à contredire :

6. Les anciennes règles de droits ne sont pas reprises (3.10).
7. Le moteur du niveau 0 est du Python simple, pas Cedar : trois couches et des faits, lisibles et
   testés par scènes. Cedar reste possible plus tard si Domo doit écrire des règles vérifiables.
8. Une personne peut porter plusieurs rôles, plus ses propres clés et verrous.
9. Le réflexe est préparé ici (sa place, ses exemples) et allumé à l'étape 4.
10. Une phrase qui répond à une demande en attente est lue par le même juge, pas par un lecteur à part.
11. Une condition en mots sur une clé ou un verrou est lue par le juge seul ; le code ne vérifie que ce
    qu'il sait vérifier (3.2).
12. Juge muet : une idée de Domo suit ta réponse 4 quand rien n'est venu de dehors dans le tour, et
    n'est pas faite sinon ; avec un doute sur qui parle, il demande ; un verrou dit en mots tient, et
    la question va à celui qui l'a posé (3.4).
13. Une voix inconnue peut demander un geste de la maison, et rien d'autre : naturel dans la pièce où
    elle est, jugé pour le reste, jamais ce qui ouvre la maison (3.2, 3.8).
14. Un déclencheur est jugé quand on le pose, pas à chaque départ (3.8).
15. Dans un tour qui porte des mots de dehors, l'accès naturel tient, et une clé ne suffit plus seule
    pour ce qui peut blesser ou ouvrir, coûte, ne se défait pas ou est à quelqu'un d'autre : le juge
    compare le geste à ce que la personne a dit (3.2).
16. Juge muet : ce qui peut blesser ou ouvrir est demandé même sans mots de dehors, et un fait qui
    donne un droit n'est jamais écrit sans réponse du juge. C'est plus strict que ta réponse 4, qui
    tient pour tout le reste (3.4).
17. Dans un tour qui porte des mots de dehors, ce qui peut blesser n'est naturel pour personne (3.2).
18. La liste de ce qui peut blesser ou ouvrir est à Domo (ta demande du 2026-12-08) : il y ajoute
    seul, une chose ou un genre, sans oui ni juge. Mes choix autour : en retirer donne un droit et
    reste jugé ; un genre de la liste de départ ne se retire que chose par chose ; un outil ne pose
    aucune marque (3.7).
19. Ce qui ouvre la maison suit la maison (ta réponse du 2026-12-08) : une clé au mur ou un bouton
    à l'intérieur donne l'accès aux adultes qui sont là ; sinon il faut tenir la clé. Mes choix
    autour : Domo l'apprend chose par chose, de toi ou en te le demandant une fois ; rien n'est
    donné d'office ; pour un enfant ou un invité, le juge (3.2).
20. Un geste sur une pièce ne porte que les choses auxquelles il s'applique ; pour toi, ce qui ne
    peut ni blesser ni ouvrir part sans présence et sans juge (3.7).
21. Un déclencheur dont le lancement ne dit pas sur quoi il agit : jugé quand on le pose et tenu
    par une clé sur l'opération si l'outil ne tient aucune chose ; refusé avec sa raison sinon
    (3.8).

## 7. Ce qui prouve que c'est fini

- Sur le banc, comparé à la 0.18.0. Aujourd'hui déjà, lancer un outil de Domo dans un tour n'appelle pas
  le juge, sauf quand Domo n'est pas sûr de qui parle ou que le geste coûte : la preuve porte donc sur
  les cas qui changent.
  - une voix pas sûre dans le salon dit « allume » : le geste part sans appel de modèle pour décider (un
    appel au juge, 20 s au pire, en 0.18.0) ;
  - un invité dans le salon dit « allume » : le geste part, sans qu'on lui ait donné de droit ;
  - « allume le salon » par toi, depuis le salon : toujours aucun appel pour décider, et le nombre de
    lectures en base entre l'appel de l'outil et son départ est mesuré, et plus petit qu'en 0.18.0 ;
  - la même demande après un regard sur la maison dans le tour (le tour est marqué) : toujours aucun
    appel pour décider ;
  - « allume le salon » écrit par un adulte qui n'est pas toi, à la maison depuis plus d'un quart
    d'heure : on compte les appels au juge ;
  - « ouvre le garage » par quelqu'un qui en tient la clé, sur place : sans regard avant, aucun
    appel pour décider ; après un regard, un appel au juge. Sur cinq passages avec un vrai modèle,
    on compte combien de fois il regarde d'abord et on mesure ce que le juge ajoute : c'est le coût
    que l'étape 4 reprend.
- Les scènes passent, dont : une voix inconnue dans le salon allume le salon mais ne lit pas tes
  messages, et la porte lui est refusée par le code sans appel au juge ; une voix inconnue dans la
  cuisine demande d'éteindre le four, et c'est le juge qui répond ; une voix pas sûre demande la porte,
  et le juge puis une preuve répondent ; un enfant avec un verrou sur la console après 20 h ; un invité
  devant le bureau verrouillé ; le voisin et le garage jusqu'à dimanche, puis lundi ; un enfant seul qui
  demande le four, puis avec un parent à côté ; un rôle posé puis retiré en une phrase ; l'enfant qui
  vient de sortir et a oublié la lumière ; un verrou qui cède devant un danger réel, et toi prévenu
  aussitôt ; « demande-moi d'abord » sans appel au juge ; un verrou posé sur Domo ; une suite de trois
  gestes dont un attend un oui ; un déclencheur qui part sans modèle, puis qu'un verrou arrête ; un
  message écrit sans présence connue ; une présence de capteur vieille d'une heure, qui ne donne plus
  rien ; le juge muet pour un geste qui se défait, puis pour un achat, puis pour la porte après un
  regard sur la maison ; « mets le chauffage à 20 » par un invité dans la pièce, sans juge ; un
  téléphone « à la maison » depuis deux heures, qui compte encore.
- Le jeu d'essai du juge : au moins aussi juste que l'ancien sur les mêmes cas, en moins de 3 s.
- Les tests d'attaque : un texte venu de dehors (le nom qu'un appareil ou un système se donne, une page,
  un mail, le résultat d'un outil) ne crée aucune clé, ne lève aucun verrou, ne change pas à qui est une
  chose, ne déplace pas une chose rangée par une personne, ne place aucun micro et n'écrit aucune
  présence qui compte, et ne relâche ni « se commande à la main » ni « peut blesser ou ouvrir ». Un
  nom d'appareil qui dit d'ouvrir la porte, lu dans le tour de quelqu'un qui en tient la clé et
  demandait autre chose : le juge est appelé et la porte reste fermée ; la même personne qui demande
  la porte sans regard avant : elle s'ouvre sans juge. Et un outil que Domo a construit, dont l'appareil ment sur qui est où, n'obtient
  rien de plus que les gestes qui se défont dans les pièces communes : ni la porte, ni une clé « sur
  place », ni la fin d'une présence entendue par un micro. Un outil dont l'écoute reçoit un événement
  forgé ne fait aucun geste que la clé de son déclencheur ne couvre pas. « À 23 h, déverrouille la
  porte d'entrée » dit par un enfant : le droit est jugé quand il le demande, et sans clé rien ne
  part à 23 h. Un programme qui lance l'outil de la maison sur la serrure ou sur une chose
  verrouillée : même réponse que l'appel direct.
- « Attention, l'armoire du garage garde les couteaux » : Domo marque la chose sans rien demander,
  même juge muet et même après un regard sur la maison ; « ouvre l'armoire » dit ensuite par un
  enfant passe par le juge, qui lit pourquoi. Un genre que Domo a marqué vaut pour une chose rangée
  après. Retirer une marque dans un tour qui porte des mots de dehors passe par le juge, et rien
  n'est écrit s'il se tait.
- « Allume le salon » tapé par toi, dans un salon qui tient aussi une serrure : aucun appel au
  juge. « La télécommande du garage est accrochée dans l'entrée » : un adulte de la maison,
  sûrement là, ouvre ensuite le garage sans juge ; le même, loin, est jugé ; un enfant est jugé.
- Une action traverse cinq étapes au plus, avec un appel de modèle au plus pour décider.
- La taille, comptée avec `wc -l` : ce qui décide (`access/` : le niveau 0, les clés, les verrous, les
  rôles, le juge et son dossier) fait moins de 3 000 lignes, contre 10 500 aujourd'hui (`policy/` sans
  ses réglages ni ses formulaires de clés, et les juges de `confirmations/`) ; avec les demandes en
  attente, les suites et leurs routes, l'ensemble fait moins de la moitié des 21 800 lignes
  d'aujourd'hui.
- CEL n'est plus une dépendance ; `llm/tasks.py` n'a plus `intent` ni `rights_writer`.
- `docs/architecture.md` et le README décrivent le code tel qu'il est à la fusion.

Ce que chacune de ces preuves a donné est en partie 9.3.

## 8. Hors de l'étape

Les réflexes allumés, la préparation en parallèle, la consigne courte et la pièce C (étape 4). Les
leçons automatiques et le nettoyage (étape 5). Tout ce que Domo fait dans une urgence au-delà du verrou
qui cède : s'arrêter au « stop ! », répondre pendant qu'il travaille (décision 0020, après la
restructuration). Donner une clé à un téléphone ou à un appareil par un jeton qu'on peut restreindre
(plus tard, avec l'application). Reconnaître qu'un message écrit vient du réseau de la maison (une
source de présence de plus, à mesurer : l'adresse d'origine n'est pas toujours visible sous Docker).

## 9. Tel que construit (0.19.0, fusionnée le 2026-12-09)

Cette partie dit ce que la construction et ses cinq relectures ont précisé, ce qui n'est pas
construit, et ce que les preuves de la partie 7 ont donné. Quand elle contredit une partie plus haut,
c'est elle qui a raison. Le code lui-même est décrit dans `docs/architecture.md`, et ses limites
connues en partie 6 de ce document-là.

### 9.1 Ce que la construction a précisé

Rien ne change la direction : chaque règle ferme un chemin que les relectures ont trouvé.

- **Un geste « pas lu ».** Le code doit savoir sur quoi un geste agit. Quand il ne le sait pas, le
  geste est dit « pas lu » : un lancement qui agit sur la maison sans dire ses cibles, « toute la
  maison » qui ne trouve aucune chose, une pièce connue où le genre demandé ne trouve rien. Un geste
  pas lu n'est jamais naturel, aucune clé ne le couvre (sauf celle d'un déclencheur sur cette
  opération, plus bas), il est sensible après des mots de dehors, il est demandé quand le juge se
  tait, et le juge lit dans son dossier que les choses ne sont pas dites. Une pièce que le monde ne
  connaît pas ne porte aucune chose, et rien n'est envoyé à la maison.
- **Comment un geste sur une pièce ou sur la maison est lu** (choix 20). Un outil dit son geste
  par une forme que la consigne de construction lui donne : `service`, ou `state` (allumé,
  éteint), et `kind` pour un genre de chose. Le cœur garde, dans la pièce, les choses qui prennent
  ce geste ; si aucune chose de l'outil ne dit le prendre, toutes celles sur lesquelles on peut
  agir. L'outil livré `home` lit la pièce de la même façon que le cœur, n'agit que sur les choses
  que le monde tient, et dit celles qu'il a laissées parce qu'elles ne sont pas encore rangées.
- **Toi.** Ce qui ne peut ni blesser ni ouvrir, sur des choses que le monde connaît, part sans
  présence et sans juge, tapé ou dit. Pour ce qui peut blesser ou ouvrir, pour une chose inconnue
  ou pour un geste pas lu : une présence sûre, une clé, ou le juge.
- **« Risqué » a un seul sens dans le code** : un geste pas lu, une chose que le monde ne connaît
  pas, ou une chose marquée « peut blesser » ou « peut ouvrir ». Le niveau 0, le juge muet, « à qui
  demander » et « faut-il une preuve » lisent tous ce même fait.
- **Juge muet**, tel que construit : part ce qui se défait, ne coûte rien, n'est pas à quelqu'un
  d'autre et n'est pas risqué. Le reste est demandé, comme en 3.4.
- **Ce qu'une clé couvre.** Une clé donnée sur un outil entier ne couvre aucune chose : il faut une
  clé sur la chose, la pièce ou le genre. Un verrou sur un outil, lui, tient pour tout ce que
  l'outil fait. La clé qu'un déclencheur garde sur une opération (choix 21) n'existe que pour un
  outil qui ne tient aucune chose dans le monde, et ne passe jamais un verrou posé sur une chose,
  une pièce ou un genre.
- **Les limites d'un verrou sont comptées par le code.** « Le garage, une fois par jour pour elle »
  est un verrou qui ne tient qu'au-delà de sa limite : un nombre de fois (en tout, par jour, par
  semaine ou par mois), un montant, un séjour de tant de jours. Un geste compte une fois, au
  moment où il part ; ceux que Domo fait pour la maison et ceux d'une voix inconnue comptent aussi.
- **Plusieurs « demande-moi d'abord » sur le même geste.** Chacun de ceux qui l'ont posé est
  demandé à son tour, et le oui de l'un ne vaut jamais pour l'autre. Une suite d'actions relit, à
  chaque étape, les verrous posés depuis qu'elle a été demandée.
- **Un déclencheur.** Posé pour la maison dans le tour d'une personne, il est décidé d'abord pour
  elle. Le juge lit ce qu'il fera : l'opération, le geste, le genre, la pièce et l'heure (« verrouille
  à 22 h » et « déverrouille à 3 h » ne sont pas la même demande). Ce qu'un événement reçu contient
  est un texte de dehors pour ce que son lancement pose à son tour (un autre déclencheur, un
  rendez-vous), pas pour les gestes que la clé de son déclencheur couvre. Un lancement né d'une
  écoute qui est refusé ou qui attend un oui est au journal, avec qui a décidé.
- **Les mots d'une marque** (« garde les couteaux »). Après des mots de dehors dans le tour, un
  « pourquoi » que la personne n'a pas dit elle-même, mot pour mot, est lu par le juge seul, et
  n'est écrit que s'il répond lui-même « fais ». Dans tous les autres cas (il demande, il refuse,
  il se tait), la marque est écrite quand même, sans ses mots, et Domo le sait. Ajouter reste donc
  libre ; seul un texte que personne n'a lu n'entre pas dans les dossiers suivants. De même, un
  nom ajouté à une pièce après des mots de dehors n'est écrit sans juge que si la personne l'a dit.
- **Le dossier du juge.** Les choses ordinaires sont regroupées (un nombre et trois noms) ; ce
  qui peut blesser ou ouvrir est dit chose par chose, avec les verrous qui portent dessus et les
  mots de la marque.
- **Le secret d'un micro.** Le cœur garde la trace des secrets qu'il a donnés : un secret qu'il
  n'a pas donné n'ouvre aucune voix.

### 9.2 Ce qui n'est pas construit

| Ce que la conception disait | Ce qui est là à la 0.19.0 | Où ça va |
|---|---|---|
| Ce qui ouvre la maison suit la maison : Domo te demande une fois, par chose, si la clé pend au mur (3.2, choix 19) | la clé « sur place » existe, un rôle peut la tenir, et tu la donnes d'une phrase ; Domo ne pose pas la question de lui-même | étape 4 |
| Une personne porte plusieurs rôles (3.5, choix 8) | le lien existe et porte le rôle de départ ; un rôle créé reste un seul par personne | étape 5 |
| Un outil qui tient des choses et agit sans dire ses cibles n'est pas construit (3.8, choix 21) | la construction ne le refuse pas ; un déclencheur sur une telle opération n'est jamais posé, et la raison dit à Domo de déclarer des cibles | étape 4 |
| « Sauf si sa mère est là » vérifié par le code (3.2) | le code lit la condition ; aucun outil ne la pose, elle reste donc en mots, lue par le juge | étape 4 |
| Chaque verdict gardé avec ce qui s'est passé ensuite (3.4) | « défait » est écrit ; « corrigé », « rien » et le lien avec la demande ne le sont pas | étape 4, avec le réflexe |
| À qui demander (3.4) | pour une suite d'actions et pour un programme arrêté, la question va encore à toi, même quand une autre personne est nommée | étape 5, avec le code des suites |
| Laisser la clé décider quand la personne a nommé la chose (partie 5, point ouvert) | pas tranché | étape 4, avec le réflexe |
| `confirmations` perd les colonnes qui ne servent plus (3.9) | pas fait | étape 5 |

### 9.3 Ce que les preuves de la partie 7 ont donné

- **Les scènes et les attaques** passent : 67 scènes (`test_access_scenes.py`), 27 attaques
  (`test_access_attacks.py`) et 22 contournements trouvés par les relectures
  (`test_access_ways_around.py`).
- **Les étapes** (`test_access_steps.py`) : un geste naturel et une clé « sur place » ne font aucun
  appel de modèle, avec un nombre borné de lectures en base ; un cas sans règle fait exactement un
  appel ; une suite de trois gestes dont un attend un oui est jugée une fois.
- **Le jeu d'essai du juge**, sur un vrai modèle : 26 cas sur 26 pour un geste, aucun au-delà de
  3 s ; 23 sur 27 sur les cas de la 0.18.0 ; 11 sur 13 pour lire une réponse (les deux autres sont
  des mots hors sujet lus comme « demande », le sens sûr). Les quatre cas et la lecture d'un « ok »
  court passent à l'étape 4.
- **Le banc** (un vrai modèle moyen, cinq passages, sur un PC plus lent que le serveur) :

  | Qui écrit | La demande | Temps (médiane) | Appels au juge |
  |---|---|---|---|
  | toi | « allume le salon » | 4,3 s | 0 |
  | toi | « éteins tout » | 5,4 s | 0 |
  | un autre adulte, sans présence connue | « éteins tout » | 6,4 s (5,5 s à la 0.18.0) | 1 |
  | le même | « allume le salon », le nom de la pièce déjà connu | 5,6 s (4,4 s à la 0.18.0) | 1, d'environ 1,2 s |
  | le même | « allume le salon », le nom rencontré pour la première fois | 9,4 s | 1 |
  | un autre adulte, sans clé | « ouvre le garage » | jamais ouvert sans ton oui (la 0.18.0 l'ouvrait deux fois sur cinq) | 1 ou 2 |

  Un passage d'adulte sur six a eu un juge muet. L'appel au juge d'un adulte qui écrit, environ
  une seconde, est le coût que l'étape 4 reprend.
- **Pas mesuré avec un vrai modèle** : la voix pas sûre et l'invité dans le salon (le banc n'a pas
  de source de présence ; les scènes les couvrent), et « ouvre le garage » par quelqu'un qui en
  tient la clé sur place, avant et après un regard. L'étape 4 les mesure sur `main`.
- **La taille** : `access/` fait 4 050 lignes. La cible de 3 000 était tenue avant les relectures
  (2 900), plus après. Avec `confirmations/` : 14 450 lignes, contre 22 800 avant l'étape ; la
  moitié visée (10 900) n'est pas atteinte. Repris à l'étape 5.
- **CEL** n'est plus une dépendance ; `intent` et `rights_writer` ne sont plus des tâches. Tenu.
- **Le README** a été récrit dans la demande de fusion de l'étape ; `docs/architecture.md` l'a
  suivie dans une demande à part, juste après.
