# Architecture de MyDomo

Ce document dit **ce qui est vrai dans le code aujourd'hui**. Il est mis à jour à chaque fusion d'une
étape de la restructuration ; s'il contredit une conception plus ancienne, c'est lui qui a raison.

État décrit : la 0.17.0. Dernière mise à jour : 2026-12-05.

Où va le projet : `superpowers/specs/2026-12-02-analyse-et-projet-de-restructuration.md`. Ce que chaque
étape changera ici est en partie 7.

## 1. En une phrase

Un assistant de maison installé chez son propriétaire : un cœur qui réfléchit avec un modèle de
langage, coupé d'internet, entouré de quelques services qui font chacun une seule chose dangereuse
(sortir, garder les secrets, lancer du code, entendre et parler).

## 2. Les services et les réseaux

Tout tient dans `compose.yaml` (`docker compose up -d`).

| Service | Paquet | Ce qu'il fait | Ce qu'il peut joindre |
|---|---|---|---|
| `edge` | Caddy | HTTPS local ; les seuls ports publiés | le cœur |
| `core` | `domo-core` | la conversation, les personnes, les droits, la mémoire, les outils, le journal | la base, le gardien, le bac à sable (par un socket Unix) ; **ni internet ni le réseau de la maison** |
| `gatekeeper` | `domo-gatekeeper` | le coffre chiffré, le relais vers les fournisseurs de modèles, les sorties des programmes | internet, le réseau de la maison, le service de parole |
| `sandbox` | `domo-sandbox` | lance les programmes que l'assistant écrit, un processus et un compte par lancement | **rien** (`network_mode: none`) |
| `speech` | `domo-speech` | le son en texte, le texte en son, l'empreinte d'une voix ; ne garde rien | joint par le gardien seul |
| `db` | PostgreSQL 17 + pgvector | deux bases : celle du cœur, et `domo_tools` pour les données des outils | le cœur |

`domo-common` porte les types partagés entre services ; `domo-talk` est un programme de texte qui parle
à l'assistant hors de la page.

## 3. Le socle : ce que le code garantit, quel que soit le modèle

1. **Le cœur ne sort pas.** Toute sortie passe par le gardien, vers une adresse ouverte exprès, dans une
   zone connue (maison, internet, machine hôte) (`domo_gatekeeper/out.py`, `reach.py`).
2. **Aucun secret n'est montré à un modèle ni à un programme.** Un secret est saisi dans un champ du
   coffre, désigné ensuite par une référence, injecté par le gardien au moment de sortir, et retiré de
   toute réponse.
3. **Le code écrit par un modèle ne tourne jamais dans le cœur.** Il tourne dans le bac à sable, sans
   réseau, avec des limites de temps, de mémoire et de processus (`domo_sandbox/limits.py`), après un
   contrôle de ses imports et une analyse statique (`madetools/checks.py`).
4. **Chaque action passe par la barrière avant de partir** (`policy/decision.py`, `policy/barrier.py`),
   y compris celles d'un programme en cours.
5. **Un contenu venu de dehors est une donnée, jamais une consigne.**
6. **Tout est au journal** (`audit/`), et les dépenses ont des plafonds tenus par le code
   (`llm/metered.py`).

## 4. Le cœur, module par module

| Module | Rôle |
|---|---|
| `channels/` | les canaux : la page (`page/`), l'API (`api/`), la voix (`voice/`). Un canal met en forme les événements d'un tour ; il ne décide de rien |
| `conversation/`, `chat/` | le tour : préparer le contexte (`prepare.py`), appeler le modèle et ses outils (`chat/agent.py`, `turn.py`), lancer une action (`execution.py`), les réveils sans message (`starts.py`), vérifier un « c'est fait » (`done_check.py`), mettre de côté un gros résultat (`shelf.py`) |
| `llm/` | le choix du modèle par tâche (`tasks.py`), les adaptateurs par fournisseur, le compte des dépenses, la parole |
| `prompts/` | les consignes des modèles : `system.md` pour la conversation, une par juge ou lecteur |
| `policy/` | le catalogue des actions et leurs risques (`catalog.py`, `open_catalog.py`), les droits, les limites, la décision |
| `confirmations/` | les demandes qui attendent un oui, le juge du oui (`judge.py`, `case.py`), les suites d'actions |
| `people/`, `accounts/`, `household/`, `identity/`, `devices/`, `proofs/`, `trust/` | les personnes et leurs fiches, les comptes, les rôles créés, les consignes du propriétaire, les indices sur qui parle, les appareils confiés, les preuves, la confiance |
| `tools/` | les outils internes de l'assistant (`registry.py`), proposés par familles (`families.py`) |
| `madetools/`, `toolsdb/`, `outward/` | les outils que l'assistant se crée : construction et contrôles, lancement, déclencheurs, base de données à lui, adresses ouvertes et comptes de service |
| `memory/`, `learning/`, `plans/`, `notes/` | les souvenirs (mots et sens, pgvector), les leçons, les rendez-vous qu'il se donne, les mots laissés |
| `texts/`, `deliveries/` | les textes qu'il écrit pour chaque lecteur, et ce que chacun a vraiment reçu |
| `upkeep.py` | la boucle de fond (toutes les 60 s) : plans, déclencheurs, réveils, demandes qui expirent, relecture de la mémoire |

## 5. Les chemins principaux

**Un message, une réponse.** Le canal reçoit le message → `prepare_turn` rassemble le contexte (la
personne, l'heure, la mémoire, les demandes en attente, les outils) → le modèle de conversation répond en
flux et appelle des outils, quatre tours d'outils au plus → le canal rend les mots à mesure.

**Une action.** L'appel d'outil arrive dans `execution.handle_tool_call` → la barrière décide d'après le
type d'action, la personne et ses droits → pour ce qui change quelque chose, le juge du oui (un appel à un
modèle moyen) dit : faire, demander un oui, prévenir, demander un oui ferme, une preuve, ou ne pas faire
→ l'action part, ou une demande attend → le journal.

**Un outil de l'assistant.** Un `MadeTool` est du Python avec une fonction `run(entry)`, des opérations
qui déclarent leurs risques (coûte, ne se défait pas, physique, sort), et des exemples. Il est construit
par un modèle, contrôlé (arguments, imports, analyse, essais à blanc, relecture), puis proposé au tour
sous le nom `t_<nom>`. Pendant qu'il tourne, il rappelle le cœur par le module `domo` : `tool` (un autre
outil), `out` (sortir par le gardien), `read` / `write` (sa base), `wake` (réveiller l'assistant),
`later`. `program_run` lance de la même façon un programme écrit sur le moment.

**Sans personne.** La boucle de fond lance les déclencheurs des outils (heure, arrivée, retour) sans
modèle, et réveille l'assistant pour un plan échu ou le résultat d'un outil ; il décide alors de parler,
d'agir ou de ne rien faire.

**La voix.** Le navigateur envoie le son → le service de parole le transcrit → un petit modèle dit si la
phrase s'adresse à l'assistant → le même tour qu'à l'écrit → la réponse est dite phrase par phrase.

## 6. Ce qui manque ou pèse (constaté le 2026-12-02)

- Aucune notion de pièce, de chose ni de présence ; aucun outil livré pour une maison.
- Aucune connexion qui reste ouverte vers l'extérieur : l'assistant ne perçoit rien entre deux messages.
- La décision d'une action traverse huit à dix couches et jusqu'à deux appels de modèle ; six juges ou
  lecteurs différents ; cinq mécanismes pour dire « d'accord d'avance » ou « interdit ».
- La préparation du tour fait une cinquantaine de lectures l'une après l'autre.
- Environ un quart du cœur sert aux droits et aux oui.

## 7. Ce que la restructuration changera ici

| Étape | Ce qui change dans ce document |
|---|---|
| 2. La maison et la bibliothèque | partie 2 : le gardien tient une écoute ; partie 4 : `world/` (pièces, choses, présence), `starter_tools/` ; partie 5 : l'index de la bibliothèque, le déclencheur `event` |
| 3. L'accès naturel | parties 4 et 5 : `access/` remplace `policy/` et la plus grande part de `confirmations/` ; le jugement en trois vitesses |
| 4. Le tour rapide | partie 5 : les réflexes, la préparation en parallèle, la consigne courte |
| 5. Les leçons et le nettoyage | partie 4 : le découpage final des modules ; les migrations réunies |

## 8. Tenir ce document

Il change dans la même demande de fusion que le code qu'il décrit. Une décision du propriétaire a sa
page dans `docs/decisions/` ; ce document n'en garde que la conséquence dans le code.
