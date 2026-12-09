# Architecture de MyDomo

Ce document dit **ce qui est vrai dans le code aujourd'hui**. Il est mis à jour à chaque fusion d'une
étape de la restructuration ; s'il contredit une conception plus ancienne, c'est lui qui a raison.

État décrit : la 0.19.0 (l'étape 3 de la restructuration). Dernière mise à jour : 2026-12-09, sur le code fusionné.

Où va le projet : `superpowers/specs/2026-12-02-analyse-et-projet-de-restructuration.md`, sa revue du
2026-12-06 (`…-revue-du-plan-domo-cree-ses-connexions.md`) et la conception de chaque étape à côté. Ce
que chaque étape changera ici est en partie 7.

## 1. En une phrase

Un assistant de maison installé chez son propriétaire : un cœur qui réfléchit avec un modèle de
langage, coupé d'internet, entouré de quelques services qui font chacun une seule chose dangereuse
(sortir, garder les secrets, lancer du code, entendre et parler). Il connaît la maison comme un monde
de pièces et de choses, que ses outils remplissent et commandent.

## 2. Les services et les réseaux

Tout tient dans `compose.yaml` (`docker compose up -d`).

| Service | Paquet | Ce qu'il fait | Ce qu'il peut joindre |
|---|---|---|---|
| `init` | `domo-core` (`init_secrets.py`) | tourne une fois : crée le mot de passe de la base et le jeton du cœur, puis ne les change plus | rien (`network_mode: none`) |
| `edge` | Caddy (`deploy/edge/Caddyfile`) | HTTPS local ; les seuls ports publiés (8443, et 8080 qui renvoie vers HTTPS). `/vault/*` va droit au gardien, tout le reste au cœur | le cœur, le gardien |
| `core` | `domo-core` | la conversation, les personnes, les droits, la mémoire, les outils, le journal | la base, le gardien, le bac à sable (par un socket Unix) ; **ni internet ni le réseau de la maison** |
| `gatekeeper` | `domo-gatekeeper` | le coffre chiffré, le relais vers les fournisseurs de modèles, les sorties des programmes, et les écoutes : des connexions WebSocket qu'il garde ouvertes pour les outils | internet, le réseau de la maison, la machine hôte, le service de parole |
| `sandbox` | `domo-sandbox` | lance les programmes que l'assistant écrit, un processus et un compte par lancement | **rien** (`network_mode: none`) |
| `speech` | `domo-speech` | le son en texte, le texte en son, l'empreinte d'une voix ; ne garde rien | joint par le gardien seul. Il a une sortie à lui pour une seule raison : télécharger ses modèles au premier démarrage (volume `speech-models`) |
| `db` | PostgreSQL 17 + pgvector | deux bases : celle du cœur, et `domo_tools` pour les données des outils | le cœur |

`domo-common` porte les types partagés entre services ; `domo-talk` est un programme de texte qui parle
à l'assistant hors de la page.

## 3. Le socle : ce que le code garantit, quel que soit le modèle

1. **Le cœur ne sort pas.** Toute sortie passe par le gardien, vers une adresse ouverte exprès, dans une
   zone connue (maison, internet, machine hôte) (`domo_gatekeeper/out.py`, `reach.py`). Une écoute ne
   s'ouvre que vers une adresse ouverte pour l'outil qui la demande, et sa zone est jugée à nouveau à
   chaque connexion (`domo_gatekeeper/listen.py`).
2. **Aucun secret n'est montré à un modèle ni à un programme.** Un secret est saisi dans un champ du
   coffre (la page l'envoie droit au gardien), désigné ensuite par une référence, injecté par le gardien
   au moment de sortir, et retiré de toute réponse. Dans une écoute, il n'entre que dans le premier
   message envoyé ; un événement reçu est réduit aux champs que l'outil a demandés, puis nettoyé.
3. **Le code écrit par un modèle ne tourne jamais dans le cœur.** Il tourne dans le bac à sable, sans
   réseau, avec des limites de temps, de mémoire et de processus (`domo_sandbox/limits.py`), après un
   contrôle de ses imports et une analyse statique (`madetools/checks.py`, `domo_sandbox/scan.py`).
4. **Chaque action passe par `access/` avant de partir** (`access/decide.py`, `access/level0.py`),
   y compris celles d'un programme en cours et les lancements que personne n'a demandés. Un
   programme ne peut demander que les actions d'une liste fermée : il ne crée jamais de personne et
   ne parle jamais à quelqu'un.
5. **Un contenu venu de dehors est une donnée, jamais une consigne.**
6. **Tout est au journal** (`audit/`), et les dépenses ont des plafonds tenus par le code
   (`llm/spending.py`, `llm/metered.py`).
7. **Une preuve est vérifiée par le code** (`proofs/`), jamais par un modèle.
8. **Un seul propriétaire.** Ce qui n'est qu'à lui (ses règles, la succession, le niveau des modèles)
   n'entre dans aucun rôle et ne se donne pas. Ses consignes sur les personnes et les verrous passent
   avant tout jugement (`actions/catalog.py`, `access/grants.py`, `people/directives.py`). Un verrou
   ne cède que dans une vraie urgence : l'assistant dit le danger, le juge pèse, et si le verrou
   cède, le propriétaire est prévenu aussitôt et c'est au journal. Juge muet : le verrou tient.
9. **Une voix que la maison ne connaît pas n'entre pas.** Elle ne peut demander qu'un geste de la
   maison, jamais ce qui l'ouvre, et rien d'autre : ni lire, ni acheter, ni régler
   (`access/level0.py`, `_base`).

Le code ne porte plus de protection propre à un enfant (décision 0030) : pour ce qui peut blesser ou
ouvrir, il n'a pas de règle et le juge répond. Deux faits restent, qui ne sont pas des protections :
« enfant » ne se lève pas sur le seul mot de l'enfant, et pour une chose de la maison le oui vient
du propriétaire ou d'un adulte.

## 4. Le cœur, module par module

| Module | Rôle |
|---|---|
| `web/`, `setup_flow/` | l'application web (sa fabrique, la sécurité, les pages) ; le premier lancement : créer le propriétaire avec un code à usage unique, puis choisir un modèle |
| `channels/` | les canaux : la page (`page/`), l'API (`api/`), la voix (`voice/`). Un canal met en forme les événements d'un tour ; il ne décide de rien |
| `conversation/`, `chat/` | le tour : préparer le contexte (`prepare.py`), appeler le modèle et ses outils (`chat/agent.py`, `turn.py`), lancer une action (`execution.py`), les réveils sans message (`starts.py`), vérifier un « c'est fait » (`done_check.py`), mettre de côté un gros résultat (`shelf.py`) |
| `llm/` | le choix du modèle par tâche (`tasks.py`), les adaptateurs par fournisseur, le compte des dépenses, la parole |
| `prompts/` | les consignes des modèles : `system.md` pour la conversation, `judge.md` pour le juge (2,6 Ko), une par lecteur |
| `access/` | la seule question : « est-ce qu'il le fait maintenant ? ». Qui demande (`actor.py`), les faits d'une demande (`question.py`), le niveau 0, dans le code (`level0.py`), le juge et ce qui décide quand il se tait (`judge.py`), l'entrée unique (`decide.py`), les clés et les verrous et qui peut les écrire (`grants.py`), les limites d'un verrou comptées par le code (`caps.py`), ce que tient chaque rôle au départ (`bundles.py`), les deux marques d'une chose (`marks.py`), une suite décidée en une fois (`chain.py`), ce qui retient encore après un oui (`again.py`), ce qu'une liste d'outils peut montrer (`gate.py`) |
| `actions/` | le catalogue des actions et leurs risques (`catalog.py`, `open_catalog.py`), à qui est ce qu'une action touche (`subjects.py`), une action décrite (`described.py`) |
| `confirmations/` | les demandes qui attendent un oui, la lecture d'une réponse à une demande (`replies.py`), les suites d'actions (`chain.py`), les routes des clients (`routes.py`) |
| `people/`, `accounts/`, `household/`, `identity/`, `devices/`, `proofs/`, `trust/` | les personnes et leurs fiches, les comptes, les rôles créés, les consignes du propriétaire, les indices sur qui parle, les appareils confiés, les preuves, la confiance ; les réglages de la maison (`household/settings.py`) |
| `world/` | le monde : les pièces (`places`), les choses (`things`), leurs genres, la présence, la pièce d'un micro. Ce qu'une source dit n'est pas la vérité : ce que l'assistant ou une personne a corrigé tient contre une nouvelle lecture. La recherche (`world_look`) se fait dans le code, sans tenir compte des accents ni des majuscules. Chaque nom dit de qui il vient (`named_by`). Ce qu'un outil a écrit d'une chose (son identifiant, son genre, son état, un nom venu de la source) est une donnée, jamais une consigne : le tour qui lit une chose est marqué comme portant un contenu de dehors, et une correction du monde faite ensuite dans ce tour (renommer, déplacer, donner à quelqu'un, dire qui est là, placer un micro, ajouter ou retirer un nom) passe par le juge. Les choses d'un outil retiré quittent le monde avec lui |
| `tools/` | les outils internes de l'assistant (`registry.py`), proposés par familles (`families.py`) ; parmi eux `world_look` et `world_set`, et `library_look` |
| `madetools/`, `toolsdb/`, `outward/` | les outils que l'assistant se crée : construction et contrôles, lancement, déclencheurs, base de données à lui, adresses ouvertes et comptes de service ; l'index de la bibliothèque (`library_index.py`), les écoutes vues du cœur (`listening.py`), l'installation des outils livrés (`starters.py`) ; sur quelles choses un lancement agit (`touched.py`), la décision d'un lancement et des gestes de son programme (`access_of.py`), la clé qu'un déclencheur garde (`trigger_key.py`) |
| `starter_tools/` | les outils livrés avec le projet, un dossier chacun (`tool.json`, `tool.py`). Un seul : `home`, pour Home Assistant. Il ne se sert que des moyens qu'un outil de l'assistant a aussi, et n'agit que sur les choses que le monde tient |
| `memory/`, `learning/`, `plans/`, `notes/` | les souvenirs (mots et sens, pgvector), les leçons, les rendez-vous qu'il se donne, les mots laissés |
| `texts/`, `deliveries/` | les textes qu'il écrit pour chaque lecteur, et ce que chacun a vraiment reçu |
| `audit/` | le journal, dont chaque ligne tient à la précédente |
| `migrations/` | 95 migrations, de 0001 à 0099 (les numéros 0058 à 0061 n'existent pas). L'étape 2 : 0082 à 0086. L'étape 3 : 0087 les clés, les verrous et les rôles de départ, 0088 et 0089 ce que tient chaque rôle au départ, 0090 la clé d'un déclencheur, 0091 l'ancien système retiré et les demandes en attente fermées, 0092 le nom gardé sur un verrou après un « oublie-moi », 0093 le oui de chacun de ceux qui ont dit « demande-moi d'abord », 0094 les deux anciens noms de tâches retirés, 0095 la marque d'un genre et les mots d'une marque, 0096 les limites d'un verrou et leur compte, 0097 l'heure d'une demande pour relire les verrous posés depuis, 0098 les secrets de micro que le cœur a donnés, 0099 le compte des gestes de l'assistant et d'une voix inconnue |
| `upkeep.py` | la boucle de fond (toutes les 60 s) : plans, déclencheurs, réveils, demandes qui expirent, relecture de la mémoire |
| `gatekeeper_client.py`, `sandbox_client.py`, `config.py`, `init_secrets.py` | parler au gardien et au bac à sable ; la configuration ; les secrets du premier démarrage |

Les autres paquets, pour ce qui pèse :

| Paquet | Fichiers |
|---|---|
| `domo-gatekeeper` | `vault.py` (le coffre, AES-256-GCM), `relay.py` (les appels aux fournisseurs : la vraie clé est injectée, les secrets masqués dans la réponse), `providers.py` (les routes des fournisseurs), `out.py` et `reach.py` (les sorties des programmes et les adresses ouvertes), `listen.py` (les écoutes : rouvertes seul après une coupure, 200 événements par seconde au plus) |
| `domo-sandbox` | `launcher.py` (lance et arrête les programmes, par places), `limits.py`, `scan.py` (l'analyse du code), `program_module.py` (le module `domo` donné au programme) |

## 5. Les chemins principaux

**Un message, une réponse.** Le canal reçoit le message → `prepare_turn` rassemble le contexte (la
personne, l'heure, la mémoire, les demandes en attente, les outils) → le modèle de conversation répond en
flux et appelle des outils, quatre tours d'outils au plus → le canal rend les mots à mesure.

**Une action.** L'appel d'outil arrive dans `execution.handle_tool_call` → `access/` rassemble les
faits : qui demande et à quel point c'est sûr, où elle est, les choses visées avec leur pièce et à
qui elles sont, l'effet du geste → le niveau 0 répond dans le code, sans modèle : oui, non,
« demande-moi d'abord », ou pas de règle. Dans l'ordre : le socle ; les verrous ; l'accès naturel ;
les clés. Un geste sur plusieurs choses est décidé chose par chose, et la plus stricte l'emporte.
Un geste sur une pièce ou sur toute la maison porte les choses qui prennent ce geste, pas tout ce
qui s'y trouve (`madetools/touched.py`) : « allume le salon » ne porte ni la serrure ni le
chauffe-eau du salon. Un geste dont le code ne sait pas sur quoi il agit est « pas lu » : jamais
naturel, couvert par aucune clé, et le juge le sait. « Risqué » a un seul sens (`Question.risky`) :
pas lu, sur une chose que le monde ne connaît pas, ou sur une chose marquée « peut blesser » ou
« peut ouvrir ».
→ sans règle, un seul juge (un appel à un modèle, 3 s au plus) dit : fais, demande, ou ne fais pas ;
à qui demander, c'est le code qui le déduit → l'action part, ou une demande attend → le journal.
Un geste que le code décide seul traverse deux étapes ; avec le juge, cinq au plus.

**L'accès naturel.** Lire, ou un geste qui se défait, sur une chose qui se commande à la main
(lumière, volet, prise, télé, son) : dans la pièce où est la personne, ou dans une pièce commune
quand elle est à la maison ; ou sur ce qui est à elle, où qu'elle soit. Jamais ce qui coûte, ne se
défait pas ou est à quelqu'un d'autre. Jamais ce qui ouvre la maison (serrure, garage, alarme) :
il faut une clé, souvent « sur place », ou le juge. Ce qui peut blesser (le four, un radiateur
d'appoint, le chauffe-eau ; pas le thermostat) n'est
naturel que pour une personne reconnue, qui n'est pas un enfant, et qui parle dans la pièce.
Pour le propriétaire, ce qui n'est pas risqué part sans présence et sans juge, tapé ou dit ; pour
le reste il lui faut une présence sûre, une clé, ou le juge.

**Les deux marques d'une chose** (« se commande à la main », « peut blesser ou ouvrir ») ont une
valeur de départ par genre de chose (`access/marks.py`). La liste est à l'assistant (décision
0034) : il marque seul une chose ou tout un genre, sans oui ni juge, avec quelques mots de
pourquoi que le juge lira ; une personne aussi. Rendre une chose moins dangereuse donne un droit :
fait tout de suite pour le propriétaire, jugé sinon, jamais écrit quand le juge se tait. Un genre
de la liste de départ ne se relâche que chose par chose ; un outil ne pose aucune marque, et une
source ne peut pas en relâcher une en changeant le genre d'une chose connue.

**Où est quelqu'un.** La pièce du micro placé qui vient d'entendre la phrase : c'est la seule
présence « sûre », quand la voix est reconnue. Sinon, une présence perçue par une chose, tant que
cette chose est en vie et qu'elle a été lue depuis moins d'un quart d'heure (elle est tenue pour
lue tant que l'écoute de son outil est ouverte) : assez pour les gestes naturels, jamais sûre. Ce qu'on lui a dit (« il est là ») ne donne aucun accès. Un message
écrit sans présence connue n'a pas de pièce.

**Les clés, les verrous, les rôles.** Une clé (`access_grants`) ou un verrou (`access_locks`) porte
sur une personne, un rôle, tout le monde, une voix inconnue ou l'assistant ; pour un type d'action,
une chose, une pièce, un genre de chose ou l'opération d'un outil ; avec une fin, des heures, des
jours, un montant, un nombre de fois, la présence de quelqu'un, ou des mots que seul le juge lit.
« Demande-moi d'abord » est un verrou que le oui de celui qui l'a posé ouvre : c'est le seul oui
que le code impose ; s'ils sont plusieurs à l'avoir posé, chacun est demandé à son tour. Un verrou
avec une limite ne tient qu'au-delà d'elle : un nombre de fois (en tout, par jour, par semaine ou
par mois), un montant, un séjour de tant de jours ; le code compte chaque geste une fois, quand il
part, ceux de l'assistant et d'une voix inconnue compris (`access/caps.py`). Une clé sur un outil
entier ne couvre aucune chose : il faut une clé sur la chose, la pièce ou le genre ; un verrou sur
un outil tient pour tout ce que l'outil fait. Ce qui ouvre la maison se tient par une clé « sur
place », qu'un rôle peut porter (décision 0035). Un rôle est un ensemble de clés et de verrous
(`roles`) : trois rôles de départ (adulte, enfant, invité) ; le propriétaire tient tout par le
socle. L'assistant les écrit lui-même
(`access_give`, `access_withdraw`, `lock_set`, `lock_lift`, les outils de rôles), et ne donne des
accès que par des rôles. Une clé se donne par celui à qui la chose appartient, ou par le
propriétaire pour la maison ; chacun lève ses verrous, le propriétaire tous. Une clé ou un verrou
n'est pas effacé : il prend fin, et ne part qu'avec la personne ou le rôle qui le porte.

**Des mots de dehors dans le tour.** Tout regard qui rend des choses marque le tour. L'accès
naturel tient ; une clé ne suffit plus seule pour ce qui peut blesser ou ouvrir, coûte, ne se
défait pas, est à quelqu'un d'autre, n'est pas lu, ou écrit un fait qui donne un droit : le juge
compare le geste aux mots de la personne. La marque vaut pour le tour, pas pour le suivant. Dans un
tel tour, deux textes ne sont écrits sans juge que si la personne les a dits elle-même : un nom
ajouté à une pièce, et les mots de pourquoi d'une marque. Ces mots-là ne sont écrits que si le
juge répond lui-même « fais » ; sinon la marque est écrite sans eux, et l'assistant le sait
(`tools/world_tools.py`).

**Le dossier du juge** est court : la personne, où elle est, ses mots, l'effet, pourquoi le code
n'a pas tranché. Les choses ordinaires y sont regroupées (un nombre et trois noms) ; ce qui peut
blesser ou ouvrir est dit chose par chose, avec les verrous qui portent dessus et les mots de la
marque ; un geste pas lu y est dit tel quel.

**Quand le juge se tait** (pas de réponse en 3 s, ou une réponse illisible) : ce qui se défait, ne
coûte rien, n'est pas à quelqu'un d'autre et n'est pas risqué part ; un verrou dit en mots tient ;
une idée de l'assistant n'est pas faite ; avec un doute sur qui parle, une preuve est demandée ;
le reste est demandé. Chaque décision est au journal, avec qui a décidé (le code ou le juge).
Chaque verdict du juge dit s'il vient du modèle ou de cette règle, et il est gardé
(`access_verdicts`), avec « défait » quand quelqu'un a défait ce qu'il avait laissé partir.

**Une suite d'actions.** Chaque étape passe par le niveau 0 avec les faits du moment où la
personne a demandé (qui elle était, où, ses clés d'alors). Si une étape au moins n'a pas de
règle, le juge lit la suite entière une fois : une demande, un oui. Au moment de partir, seuls le
socle et un verrou posé depuis sont relus.

**Dire ce qui est fait.** Un lancement qui n'a rien atteint (il a seulement lu, tout a été refusé
avant de partir, ou il n'a fait que ranger dans sa base ou dans le monde) n'est pas un geste ; un
lancement dont on ignore l'issue (réponse trop lente ou trop grosse après l'envoi) n'est jamais
compté comme « rien de fait ». Quand une réponse dit qu'une chose vient d'être faite et que rien
n'a agi dans le tour, elle est retirée et l'assistant répond à nouveau, deux fois au plus
(`chat/agent.py`, `MOST_HANDED_BACK`). La vérification et l'assistant reçoivent alors ce qui a
vraiment agi dans ses dernières réponses de la conversation, et jusqu'où elles sont vues
(`conversation/done_check.py`, `EarlierReach`) : « c'était fait avant » n'est faux que dans cette
portée. Le code n'écrit jamais ses mots : la réponse qui reste part telle quelle, et le fait est
noté.

**Un outil de l'assistant.** Un `MadeTool` est du Python avec une fonction `run(entry)`, des opérations
qui déclarent leurs risques (coûte, ne se défait pas, physique, sort), et des exemples. Une requête
faite avec un compte se déclare d'après ce qu'elle fait, jamais d'après sa méthode : lire ne déclare
rien, commander une chose de la maison est physique. Il est construit
par un modèle, contrôlé (arguments, imports, analyse, essais à blanc, relecture), puis proposé au tour
sous le nom `t_<nom>`. Pendant qu'il tourne, il rappelle le cœur par le module `domo` : `begin` (dire
quelle opération il commence, et ce qu'elle coûte), `act` (une action du catalogue), `tool` (un autre
outil), `out` (sortir par le gardien), `read` / `write` (sa base), `wake` (réveiller l'assistant),
`later`, `world` (ranger et lire ses propres choses dans le monde), `listen` (demander une écoute) et
`when` (se faire lancer quand un événement arrive). `program_run` lance de la même façon un programme
écrit sur le moment. Un outil qui agit sur la maison dit son geste par une forme que la consigne de
construction lui donne (`service`, ou `state`, et `kind` pour un genre de chose) : c'est ce que le
cœur lit pour savoir quelles choses un lancement touche. Un lancement que le juge a laissé partir
couvre les gestes de son programme sur les mêmes choses : ils ne sont pas jugés une seconde fois.

**La bibliothèque.** Un outil a trois origines possibles : construit par l'assistant, livré comme outil
interne, ou livré comme outil de départ (`starter`). Un outil de départ passe les mêmes contrôles, sauf
la relecture par un modèle ; si l'assistant l'a changé, il garde sa version et sait qu'une plus récente
existe. Chaque tour porte un index d'une ligne par outil, juste après le texte fixe ; `library_look`
donne la fiche d'un outil et l'ouvre pour le tour. Huit outils au plus sont proposés pour un appel
direct ; le temps et les tokens de chaque voie (appel direct ou programme) sont notés. Une demande
refusée dit l'appel exact qui la débloque (`needs`).

**La maison.** L'outil `home` se branche dans la conversation : l'adresse est dite, le jeton saisi au
coffre. `sync` range les pièces et toutes les choses dans le monde, nommées ou non ; `look` lit ;
`act` fait un geste sur des choses, sur une pièce ou sur toute la maison en un appel, et rend pour
chaque chose ce qui était voulu et ce que la maison dit : l'état qu'elle annonce avoir changé, et
pour le reste une relecture. Il n'agit que sur les choses que le monde tient, et lit une pièce comme
le cœur la lit. Il dit quand rien n'est parti, quand la maison n'en a rien fait, combien de choses
il a laissées au-delà de cinquante, et combien ne sont pas encore rangées dans le monde. `heard` reçoit les événements. Un rangement dont la réponse n'est pas toute
la maison, ou ne liste aucune chose, ne change rien au monde ; un nom trop long est coupé, et le
rangement dit combien. Le tour ne porte que la pièce de la personne, ce qui s'y trouve et qui est là,
comme des données.

Quand un lancement range pour la première fois les choses d'un outil dans le monde, quel que soit
l'outil, le cœur ajoute une phrase à lui (`WORLD_FILLED_NAMING`) : les mots des personnes sont
comparés dans le code aux noms du monde, donc une pièce nommée dans une autre langue que celle de la
maison n'est pas trouvée par leurs mots. C'est un fait, pas un ordre : l'assistant juge quoi nommer.
Une présence qu'un outil écrit a pour source `house_system`, et ne dépasse pas 0,75.

**Sans personne.** Le droit d'un déclencheur se décide quand on le pose (`madetools/trigger_key.py`) :
dans le tour de la personne, pour elle d'abord, ou sur l'idée de l'assistant ; le juge, s'il est
appelé, lit ce que le déclencheur fera (l'opération, le geste, le genre, la pièce, l'heure). Le
déclencheur garde alors une clé à lui : cette opération, ces choses, pour cette personne. Si son
lancement ne dit pas ses cibles, la clé porte sur l'opération seule, et seulement pour un outil qui
ne tient aucune chose dans le monde ; sinon le déclencheur n'est pas posé, et l'assistant sait
pourquoi. La boucle de fond lance ensuite les déclencheurs des outils (heure, arrivée, retour) sans
modèle : le niveau 0 décide seul, avec cette clé. Un verrou posé depuis gagne ; ce qui demanderait
un oui ne part pas, et l'assistant est alors réveillé une fois avec la raison. Elle réveille l'assistant pour un plan échu ou le résultat d'un outil ; il décide alors de parler,
d'agir ou de ne rien faire. Un quatrième déclencheur, `event`, lance l'opération d'un outil quand son
écoute reçoit quelque chose : par lots d'une seconde, sans appel à un modèle, un seul lancement à la
fois par déclencheur. Ce qu'un événement contient est un texte de dehors pour ce que son lancement
pose à son tour (un autre déclencheur, un rendez-vous), pas pour les gestes que sa clé couvre ; un
lancement né d'une écoute qui est refusé ou attend un oui est au journal. Quand une écoute a pu manquer quelque chose (elle s'est rouverte, des événements
ont été perdus en route, un lancement a échoué, l'outil mis de côté revient), le cœur relance
l'opération de rattrapage que l'outil a nommée, et aucune s'il n'en a pas nommé : une à la fois, douze
par heure et par écoute au plus. Un rattrapage qui attend son tour le note au journal.

**La voix.** Le navigateur envoie le son → le service de parole le transcrit → un petit modèle dit si la
phrase s'adresse à l'assistant → le même tour qu'à l'écrit → la réponse est dite phrase par phrase. Une
voix que personne ne connaît n'a qu'un outil : un geste de la maison, décidé comme « quelqu'un, dans
la pièce de ce micro ». Ce qui se commande à la main dans cette pièce part ; ce qui ouvre la maison
est refusé par le code ; le reste est jugé ; un micro sans pièce ne fait aucun geste. L'identifiant
d'un micro est un secret que le cœur donne au navigateur et dont il garde la trace : un secret
qu'il n'a pas donné n'ouvre aucune voix. Elle reçoit
sinon une réponse courte, et un mot est laissé à la personne de la page
(`channels/voice/stranger.py`, `stranger_gesture.py`). Une voix pas sûre fait les gestes naturels
comme tout le monde ; pour ce qui tient à la personne qu'elle semble être, le juge répond, puis une
preuve est demandée si la chose est sensible.

## 6. Ce qui manque ou pèse (constaté le 2026-12-02, revu le 2026-12-09 à la fusion de l'étape 3)

- Les moyens de connexion s'arrêtent au web : requêtes HTTP et écoute WebSocket. Rien pour trouver un
  appareil, parler un autre langage, garder un programme en vie, ni montrer quoi que ce soit (décision
  0033).
- L'outil livré `home` pèse 38 800 caractères ; un outil que l'assistant écrit en a 20 000 au plus au
  départ (`code_chars`). Tant que ce réglage n'est pas monté, il ne peut ni écrire un outil de cette
  taille, ni garder une version changée de `home` (décision 0029).
- Les deux preuves de l'étape 2, mesurées avec un vrai modèle moyen sur le code produit juste avant
  la tête finale, cinq passages chacune :
  - « allume le salon », dans une maison dont les noms sont dans une autre langue que celle de la
    maisonnée : tenue une fois le nom appris. La première fois qu'une pièce est dite dans la langue
    de la maisonnée coûte un tour long (13,2 s, une seule mesure ; 8,5 s à la 0.17.0 pour cette
    première demande) : l'assistant agit sur la pièce qui convient et garde lui-même le nom.
    Ensuite, pour n'importe qui, 4,4 s en médiane (quatre passages, de 4,09 à 4,97 s), sous les
    4,7 s visées. « éteins tout » : cinq fois sur cinq, 5,5 s en médiane (8,0 s à la 0.17.0).
  - le rejeu des relais : pas tenue. L'étape est fusionnée quand même et la preuve est exigée à
    l'étape 4 (décision 0022, 2026-12-07), avec ses causes : l'assistant cesse d'essayer et refuse
    alors que la personne lui dit « essaie » ; des réponses annoncent ou inventent un geste que rien
    n'a fait et que la vérification laisse passer ; un faux souvenir (« les treize ont été
    testés ») est gardé et donné à la personne suivante.
- La vérification d'un « c'est fait » ne voit que les dernières réponses de l'assistant dans la
  conversation : ce qu'il dit avoir fait avant elles, par un plan ou ailleurs n'est comparé à rien.
  Une ligne d'action inventée dans une réponse passe aussi, et il imite les lignes d'action que son
  historique garde dans ses anciens messages (`conversation/prepare.py`). Repris à l'étape 4.
- Un programme qui a marché n'est pas gardé comme appel direct : il faut encore le construire comme un
  outil. Repris à l'étape 4.
- Les preuves de l'étape 3 (la conception de l'étape, partie 9.3). Sur le banc, avec un vrai modèle
  moyen : le propriétaire qui écrit « allume le salon » attend 4,3 s et « éteins tout » 5,4 s,
  sans appel au juge. Un autre adulte qui écrit, sans présence connue, paie un appel au juge
  d'environ une seconde : 6,4 s pour « éteins tout » (5,5 s à la 0.18.0), 5,6 s pour « allume le
  salon » une fois le nom de la pièce connu (4,4 s). Un passage d'adulte sur six a eu un juge
  muet. Le jeu d'essai du juge : 26 cas sur 26 pour un geste ; 11 sur 13 pour lire une réponse.
  Pas mesuré avec un vrai modèle : une voix pas sûre, un invité dans la pièce, une clé « sur
  place ». Repris à l'étape 4.
- Qui écrit n'a pas de présence sûre. Sans présence perçue par une chose, un geste écrit par
  quelqu'un d'autre que le propriétaire passe par le juge, même pour une lampe ; et pour le
  propriétaire lui-même dès que le geste est risqué. Repris à l'étape 4.
- Ce qui ouvre la maison : l'assistant ne demande pas de lui-même, la première fois, si la clé pend
  au mur (décision 0035) ; tant que personne ne lui a rien dit, un adulte à la maison passe par le
  juge pour le garage. Un bouton, un script ou une scène qui ouvre n'est pas marqué au départ :
  c'est à l'assistant de le marquer. Repris à l'étape 4.
- Quand le juge demande, c'est au propriétaire que la question va pour une suite d'actions ou un
  programme arrêté, même si une autre personne est nommée (celle à qui la chose appartient, celle
  qui a dit « demande-moi d'abord »). Et ce qu'une demande produit quand c'est la personne nommée
  qui a répondu (un lien d'invitation, un formulaire du coffre) n'apparaît sur aucune page.
- Une condition « quand telle personne est là » sur une clé ou un verrou : le code sait la lire,
  aucun outil ne la pose ; elle reste en mots, lus par le juge.
- Une personne ne porte qu'un rôle créé à la fois : le lien `person_roles` existe et ne porte que
  le rôle de départ. Trois refus restent écrits par rôle dans des outils (reprendre l'invitation
  d'un autre, retirer la voix de quelqu'un, reprendre un appareil).
- Les verdicts du juge sont gardés avec « défait », mais pas avec « corrigé », « rien », ni le lien
  avec la demande : il faudra les trois pour que le réflexe de l'étape 4 apprenne.
- Une demande entière peut coûter plus d'un appel au juge : un programme qui agit sur d'autres
  choses que son lancement ; la lecture d'un oui dit en mots ; la pesée du oui d'un autre adulte ;
  une demande changée ; chaque nom de pièce appris après le premier rangement. Deux consignes de
  modèle lisent encore la voix (étape 4).
- Ce qu'un programme fait une fois lancé n'est pas lu chose par chose partout : une sortie est
  décidée sur sa zone, ce qu'elle écrit et son compte, pas sur la chose qu'elle commande. Le cœur
  lit les choses d'un lancement d'après ses arguments ; un outil que l'assistant construit et qui
  trouverait lui-même les choses d'une pièce n'est tenu que par la forme que la consigne de
  construction lui donne. À l'étape 4, le cœur trouve les choses et donne leurs identifiants au
  programme.
- La clé d'un déclencheur n'est liée ni à la version de l'outil ni aux arguments jugés : un outil
  refait la garde. Celle d'un déclencheur sur une pièce garde les choses de la pièce au moment où
  il a été posé. La clé du déclencheur qu'une écoute pose pour elle-même est écrite sans être
  jugée ; elle porte sur l'outil entier, donc sur aucune chose.
- Ce qui est écrit sans juge et que le juge lira ensuite comme une donnée : un nom donné après des
  mots de dehors (200 caractères au plus) ; dans un tour sans mots de dehors, les mots de pourquoi
  d'une marque, que n'importe qui peut remplacer en reposant la même marque. Ajouter une marque
  est libre pour tout le monde, un invité ou un enfant compris : cela peut faire demander plus,
  jamais moins.
- Un secret de micro copié n'est jamais retiré : rien n'efface ce que le cœur a donné.
- Le journal des lancements refusés d'une écoute n'a pas de borne : un appareil bavard sous un
  verrou écrit une ligne par lancement refusé. Repris à l'étape 5.
- Un verrou posé sur l'assistant fait demander un oui pour tout lancement pas lu qu'il fait hors
  d'un tour, quel que soit l'outil : plus large que le verrou.
- La préparation du tour fait une cinquantaine de lectures l'une après l'autre.
- `access/` fait 4 050 lignes (3 000 visées). Avec `confirmations/` : 14 450, contre 22 800 pour
  `policy/` et `confirmations/` avant l'étape 3 ; la moitié visée (10 900) n'est pas atteinte, et
  `confirmations/service.py` en fait 3 800 à lui seul. Des commentaires et des tests citent encore
  les numéros des relectures plutôt que la raison. Repris à l'étape 5.

## 7. Ce que la restructuration changera ici

| Étape | Ce qui change dans ce document | Décisions |
|---|---|---|
| 2. La maison et la bibliothèque | **faite (0.18.0)** : le gardien tient des écoutes, `world/`, `starter_tools/`, l'index de la bibliothèque, l'appel direct, le déclencheur `event` | 0025, 0028, 0029, 0033 |
| 3. L'accès naturel | **faite (0.19.0)** : `access/` remplace les droits de `policy/` et les juges de `confirmations/` ; un seul juge, trois verdicts ; les rôles sont des ensembles de clés et de verrous ; plus de protection figée pour un enfant ; la liste de ce qui peut blesser est à l'assistant | 0023, 0024, 0026, 0030, 0031, 0034, 0035 |
| 4. Le tour rapide | partie 5 : les réflexes, la préparation en parallèle, la consigne courte, « seulement ce qui te sert ». La preuve du rejeu des relais, reportée de l'étape 2, y est exigée (partie 6). Le tour refait ne doit rien supposer qui empêche l'assistant de répondre pendant qu'il travaille, ni de s'arrêter au « stop ! ». Ce que l'étape 3 lui laisse est en partie 6 | 0020, 0026, 0027, 0035 |
| 5. Les leçons et le nettoyage | partie 4 : le découpage final des modules. Réunir les migrations en une seule est une proposition qui reste à trancher avec le propriétaire | 0032 |
| Après les cinq étapes et l'essai du propriétaire : l'assistant crée ses connexions | parties 2, 3 et 5 : trouver les appareils, un tuyau tenu par le gardien pour d'autres langages que le web, un programme qui reste en vie, ce qui s'affiche sur un écran ou un téléphone, sortir et prendre un outil | 0033, 0013, 0016 |

## 8. Tenir ce document

La mise à jour est écrite avec la conception de l'étape, pas par qui construit, et elle entre dans la
demande de fusion de l'étape qu'elle décrit : le document et le code changent ensemble. Une décision du
propriétaire a sa page dans `docs/decisions/` ; ce document n'en garde que la conséquence dans le code.
