# Le plan revu : Domo crée ses connexions

Date : 2026-12-06. Revue des cinq étapes de la restructuration
(`2026-12-02-analyse-et-projet-de-restructuration.md`, partie 7) après ce que tu as dit ce jour-là
(décision 0033). Ce document ne construit rien : il dit ce qui change dans le plan, ce qui bouge, et ce
que ça coûte.

## 1. Ce que tu as dit, en une phrase

La maison se commande par Domo, pas par Home Assistant à travers Domo. Le projet livre des **moyens** ;
avec eux, Domo construit lui-même ses connexions et ce qui s'affiche. Home Assistant reste un choix.
Plus tard, des outils tout faits pourront être partagés entre installations, comme des plugins.

## 2. Ce que Domo sait déjà construire (vérifié dans le code)

**Aujourd'hui (0.17.2).** Un outil que Domo s'écrit peut :

- envoyer des requêtes web (HTTP et HTTPS) à une adresse de la maison ou d'internet, ouverte exprès pour
  cet outil. Domo ouvre l'adresse lui-même ; c'est jugé, et tu le vois ;
- se servir d'un secret qu'il ne voit jamais : il crée la fiche du compte, la personne tape le secret
  dans le champ du coffre, le gardien l'injecte (un en-tête, une authentification, un corps de
  connexion) ;
- garder ses données dans sa base, se relancer à une heure, à une arrivée, à un retour, et réveiller
  Domo.

Il ne peut pas : garder une connexion ouverte, recevoir quelque chose qu'un appareil lui envoie, trouver
un appareil, parler autre chose que le web, montrer quoi que ce soit (un message est du texte simple).

**Avec l'étape 2 (en construction).** S'ajoutent, et ils sont génériques : une écoute WebSocket tenue
par le gardien, un déclencheur « quand un événement arrive », et le monde (pièces, choses, présence) que
n'importe quel outil peut remplir pour les choses qu'il commande. L'outil `home` est un dossier (une
fiche et un programme) : c'est déjà la forme d'un plugin.

Mais Domo ne pourrait pas construire `home` lui-même aujourd'hui : la consigne qui lui apprend à écrire
un outil ne parle ni du monde, ni de l'écoute. C'est le point à corriger d'abord (partie 4).

## 3. Les moyens qui manquent

| Le moyen | Aujourd'hui | Ce qu'il faudrait | Ce qui le borne |
|---|---|---|---|
| **Joindre plusieurs appareils** | une adresse exacte par outil, ouverte par Domo ; pas de limite de nombre | rien de plus pour commencer | les zones du gardien ; tu peux fermer une adresse pour tous les outils |
| **Un appareil au certificat fait maison** (beaucoup de ponts et de boîtiers) | refusé : seuls les certificats reconnus passent | pour une adresse de la zone « maison » seulement, le gardien retient le certificat vu la première fois et refuse s'il change | jamais pour internet |
| **Trouver les appareils** | rien | une recherche bornée que le gardien fait sur le réseau de la maison ; les annonces des appareils (mDNS, SSDP) demandent une pièce posée sur le réseau de la machine : à mesurer | la zone « maison » seule ; un rythme et un nombre plafonnés ; ce qu'un appareil dit de lui-même est un contenu de dehors |
| **Parler autre chose que le web** (MQTT, et les autres) | rien ; l'outil ne peut même pas découper des octets (`struct`, `hmac`, `xml` sont interdits) | un tuyau tenu par le gardien vers une adresse ouverte (TCP, TLS, UDP), et un programme de Domo qui reste en vie pour le lire : Domo écrit le langage lui-même | le bac à sable reste sans réseau ; tout passe par le gardien ; mémoire, processeur et débit plafonnés |
| **Rester à l'écoute** | étape 2 : WebSocket, messages JSON | le même tuyau, et une porte d'entrée pour un appareil qui envoie de lui-même, depuis la maison seulement | le secret n'est jamais dans le programme ; rien n'entre d'internet |
| **Une clé radio sur le serveur** (Zigbee, Z-Wave, Thread) | rien : aucun périphérique n'est donné à un conteneur | le port de la clé donné au gardien par celui qui installe, puis le même tuyau | c'est un geste fait sur le serveur, jamais par un programme |
| **Montrer quelque chose** | rien : texte simple, cartes fixées par le code | une page que Domo écrit, servie à part et sans réseau à elle, pour une personne ; on peut la poser sur l'écran d'accueil d'un téléphone | chaque bouton passe par les droits de qui regarde ; tout ce qui s'affiche peut aussi se dire (décision 0013) |
| **Sortir un outil, en prendre un** | rien | écrire un outil dans un dossier, et en lire un comme un contenu de dehors : mêmes contrôles qu'un outil que Domo construit (décision 0010) | aucun secret ni adresse de l'installation dans le dossier |
| **Mettre un plugin en ligne**, un dépôt git par plugin | Domo peut déjà parler à un service d'internet par ses requêtes web, avec un jeton que tu tapes dans le coffre : de quoi créer un dépôt et y poser des fichiers. Il ne peut pas créer un compte : il faudrait piloter un navigateur, et le mot de passe est à toi | sortir l'outil en dossier (ligne du dessus) ; un contrôle de ce qui part ; plus tard, le navigateur piloté (décision 0003) pour t'aider à créer le compte | ton accord à chaque publication ; rien de secret, de personnel ou de ta maison dans ce qui part |

**Une limite à dire tout de suite.** Pour une clé radio, « Domo écrit tout lui-même » n'est pas réaliste
aujourd'hui : le langage d'un réseau Zigbee tient en dizaines de milliers de lignes. Deux chemins
possibles : un programme qui existe déjà tourne à côté de Domo et lui parle en MQTT (comme Home
Assistant, c'est alors un choix de celui qui installe) ; ou Domo se sert de bibliothèques venues
d'ailleurs, contrôlées comme le reste. À trancher avec toi quand ce chantier sera conçu.

## 4. Ce que ça change, étape par étape

**Étape 2 (la maison et la bibliothèque), presque finie.** Elle n'est pas arrêtée, et sa conception
n'est pas récrite pendant qu'on la construit. Ce que je demande pour elle :

- avant sa fusion, pour que le principe soit vrai dès la 0.18.0 :
  - la consigne qui apprend à Domo à écrire un outil décrit le monde, l'écoute, le déclencheur
    d'événement et la façon de nommer les choses visées ;
  - quand une écoute se rouvre, c'est l'outil qui dit quelle opération relancer (aujourd'hui le cœur
    relance toujours `sync`, le nom d'une opération de `home`) ;
  - plus rien dans le cœur, le gardien ou le monde ne porte le nom de `home` ou de Home Assistant, même
    dans un commentaire ;
  - une preuve : un outil d'origine « Domo », sans aucun privilège d'outil de départ, se branche à un
    faux appareil (une requête web et une écoute), remplit le monde et reçoit un événement ;
- juste après, sans bloquer la fusion : la phrase qui fait nommer les pièces après un premier rangement
  vaut pour tout outil, pas seulement pour un outil de départ ; tout outil peut dire ce qu'il lui faut
  pour être branché (une adresse, un secret) ; `struct`, `hmac` et `xml` sont permis ; le certificat fait
  maison d'un appareil de la maison est retenu ; la taille permise d'un outil (20 000 caractères au
  départ, `home` en fait 28 000) est revue ;
- rien à changer : l'écoute, le déclencheur d'événement, le monde borné outil par outil, les genres de
  choses en texte libre, l'outil `home` comme dossier. `home` reste, éteint tant que personne ne le
  demande : c'est le premier outil donné d'avance, sous la forme que tu décris pour plus tard.

**Étape 3 (l'accès naturel).** Sa conception ne suppose plus Home Assistant : une présence compte quand
elle vient d'une chose qui perçoit, par l'outil qui commande cette chose, quel qu'il soit ; la pièce
d'une chose vient de l'outil qui la range la première fois ; le test d'attaque porte sur le nom qu'un
appareil se donne. Un point de plus : un outil ne peut écrire une présence que pour ses propres choses,
jamais « entendu par un micro » ni « on me l'a dit ». Rien d'autre ne bouge.

**Étape 4 (le tour rapide).** Rien ne s'ajoute. Deux précautions : le chemin direct et le réflexe
décident chose par chose, quel que soit l'outil qui la commande ; ce que Domo doit savoir pour
construire une connexion reste dans la consigne de construction, pas dans sa consigne de tous les jours.

**Étape 5 (les leçons et le nettoyage).** Rien ne s'ajoute. Le nettoyage vérifie qu'un outil ne garde
rien qui le lie à cette installation (ni identifiant, ni adresse, ni secret dans son dossier).

**Après ton essai : un nouveau chantier, « Domo crée ses connexions ».** Dans l'ordre : trouver les
appareils ; le tuyau et le programme qui reste en vie (MQTT d'abord) ; la clé radio ; ce qui s'affiche
sur un écran ou un téléphone ; sortir et prendre un outil, puis le mettre en ligne dans son dépôt git,
avec ton accord. Les plugins seront ensuite tenus par les Domo eux-mêmes, à plusieurs, si leurs
propriétaires le permettent (décision 0033) : rien n'est conçu pour ça aujourd'hui. L'affichage rejoint
les chantiers déjà prévus des ordinateurs (décision 0013) et du téléphone (décision 0016). Il aura sa
conception courte, avec tes retours d'essai.

## 5. Ton essai

Il reste **à la fin des cinq étapes**. Ce que tu pourras y faire :

- brancher ta maison par Home Assistant, avec l'outil `home` ;
- ou demander à Domo de se brancher lui-même à un appareil du réseau qui parle le langage du web, en
  lui donnant son adresse (« branche-toi à la prise connectée du bureau, elle est à telle adresse ») :
  il écrit l'outil, range la chose dans la bonne pièce, et la commande.

Ce qui n'y sera pas encore : trouver les appareils tout seul, ceux qui passent par MQTT ou par une clé
radio, et tout ce qui s'affiche.

## 6. Ce que ça coûte

- L'étape 2 fusionne un peu plus tard : quatre petits points avant, cinq juste après.
- Un chantier de plus après ton essai, de la taille d'une étape. Il élargit ce que Domo peut joindre :
  chaque moyen est donc construit derrière le gardien, avec sa preuve d'attaque.
- Une connexion que Domo construit coûte des tokens et du temps la première fois, là où un outil livré
  ne coûte rien. C'est la raison de ta dernière phrase : plus tard, des outils partagés.

## 7. Ta réponse et mes choix

Ta réponse du 2026-12-06, à la question « où places-tu le gros morceau ? » : « Après ton essai ». Les
cinq étapes restent comme prévu, ton essai vient à leur fin, le nouveau chantier ensuite.

Mes choix, à contredire :

1. L'outil `home` reste livré, éteint tant que personne ne le demande. Tu as dit qu'il « peut rester si
   besoin » ; il sert aussi d'exemple à suivre pour Domo, et de premier plugin.
2. La petite partie (les quatre points de l'étape 2) passe avant sa fusion, pas après.
3. Le langage d'un appareil est écrit par Domo dans le bac à sable ; le gardien ne tient que le tuyau.
   Le gardien n'apprend donc aucun langage d'appareil, et rien de tout fait n'est livré.
4. La clé radio vient après le réseau, et son chemin se décide avec toi à la conception (partie 3).
