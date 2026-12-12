<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-fr-dark.png">
    <img src="docs/assets/banner-fr-light.png" alt="MyDomo. Une IA qui s'installe chez toi, et qui apprend ta maison." width="100%">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/Kylian-MB/mydomo/actions/workflows/ci.yml"><img src="https://github.com/Kylian-MB/mydomo/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-MIT-1f5fbf" alt="Licence MIT"></a>
  <img src="https://img.shields.io/badge/tourne%20sur-ton%20mat%C3%A9riel-1f5fbf" alt="Tourne sur ton matériel">
  <img src="https://img.shields.io/badge/%C3%A9tat-jeune%2C%20en%20d%C3%A9veloppement%20actif-e0a030" alt="État : jeune, en développement actif">
</p>

<p align="center">
  <a href="#essaie-le">Essaie-le</a> ·
  <a href="#ce-qui-le-rend-différent">Ce qui le rend différent</a> ·
  <a href="#comment-ça-marche">Comment ça marche</a> ·
  <a href="#où-en-est-le-projet">Où en est le projet</a> ·
  <a href="docs/guide.fr.md">Guide complet</a> ·
  <a href="README.md">English</a>
</p>

**MyDomo est un assistant IA auto-hébergé, pour toute une maison.** Il s'appelle
Domo tant que tu ne lui as pas donné un autre nom. Le premier jour, il ne sait
rien : ni ta maison, ni les tiens, ni même à quoi il va te servir. Tu lui parles
avec tes mots, au clavier ou à voix haute. Il apprend qui vit là, retient ce qui
compte, s'occupe de la maison, et quand il n'a pas d'outil pour ce que tu
demandes, il peut en écrire un.

<p align="center">
  <img src="docs/assets/demo.gif" alt="Une conversation avec Domo : il allume le salon, prévoit un rappel, laisse un mot à Alex, puis éteint tout." width="760">
  <br>
  <sub>La vraie interface (ici en anglais), sur une maison simulée. Pour cette démo, les phrases de Domo sont écrites d'avance et les attentes sont coupées ; les actions, elles, sont vraiment faites.</sub>
</p>

## Ce que tu peux lui dire

| Tu dis | Ce qu'il fait |
| --- | --- |
| *« Connecte Home Assistant, il est à 192.168.1.10. »* | Il te demande un jeton dans un formulaire à usage unique, puis découvre tes pièces et tes appareils, et les écoute. |
| *« On va dormir, éteins tout. »* | Il éteint tout, puis relit la maison pour vérifier que c'est bien éteint. |
| *« Sam dort chez nous pendant 3 jours. »* | Il fait une invitation qui se termine toute seule. |
| *« Le voisin peut ouvrir le garage jusqu'à dimanche. »* | Il donne cet accès, et seulement jusqu'à dimanche. |
| *« Pas de console pour les enfants après 20 h. »* | Il pose un verrou. Insister ne le lève pas : c'est une règle dans le code, pas une ligne dans une consigne. |
| *« J'ai prêté 20 euros à Alex, note-le. »* | Pas d'outil pour ça ? Il écrit un petit programme, s'en sert, et peut le garder pour la prochaine fois. |
| *« Rappelle-moi demain à 8 h d'arroser les plantes. »* | Il le prévoit, et revient vers toi de lui-même. |

Pas de menus à apprendre, pas d'automatisations à écrire. Tu parles.

## Ce qui le rend différent

- **Il part de zéro et il grandit.** Pas de personnalité toute faite, pas de
  pièces à déclarer, pas de liste de routines. Ce qu'il sait, il l'a appris chez
  toi.
- **Il connaît des personnes, pas seulement des appareils.** Adultes, enfants,
  invités : chacun a sa discussion et ses accès. Il retient qui lui a dit quoi, et
  à quel point le croire.
- **Il juge, dans des limites tenues par le code.** Quelqu'un qui vit là et
  se trouve dans le salon peut demander la lumière, comme il appuierait sur
  l'interrupteur. Ouvrir la porte d'entrée, c'est autre chose. Les verrous et les limites de dépense sont des
  règles dans le code, pas des vœux dans une consigne.
- **Il se fabrique ses outils.** Quand rien de ce qu'il a ne convient, il peut
  écrire un programme, le faire contrôler, et le garder.
- **Il peut entendre et parler.** La voix devient du texte, et le texte de la voix,
  sur ta propre machine. Le son n'est jamais enregistré.
- **Tes clés restent à toi.** Elles vont de ton navigateur à un coffre chiffré. La
  partie de Domo qui te parle ne peut pas les lire.
- **Tu choisis l'IA.** Anthropic, OpenAI, Google, ou un modèle qui tourne chez toi
  derrière un serveur compatible OpenAI. Il prend le bon modèle pour chaque tâche et
  respecte le budget que tu fixes.

<table>
  <tr>
    <td width="50%"><img src="docs/assets/household.png" alt="La page de la maison : les personnes que Domo connaît, leur rôle et les invitations qui attendent."></td>
    <td width="50%"><img src="docs/assets/audit.png" alt="Le journal : chaque action importante, qui l'a demandée et comment elle a été décidée."></td>
  </tr>
  <tr>
    <td align="center"><sub>Les personnes de la maison, tenues par Domo lui-même</sub></td>
    <td align="center"><sub>Chaque action importante, dans un journal où toute modification se voit</sub></td>
  </tr>
</table>

### Faut-il Home Assistant ?

Non, mais ils vont bien ensemble. Home Assistant sait parler à tes appareils ;
MyDomo est celui à qui tu parles, qui connaît les personnes, se souvient et
décide. Il est livré avec un outil qui relie les deux.

## Essaie-le

Il te faut un ordinateur toujours allumé sous **Linux 64 bits**, **Docker 28 ou
plus récent avec Compose**, `git`, et une clé d'API d'un fournisseur d'IA (ou un
modèle à toi derrière un serveur compatible OpenAI).

```bash
git clone https://github.com/Kylian-MB/mydomo.git domo
cd domo
cp .env.example .env      # puis mets l'adresse de ton serveur dans DOMO_SITE_ADDRESSES
docker compose up -d      # le premier démarrage construit les images : quelques minutes
docker compose logs core | grep "setup code"
```

Ouvre `https://<l'adresse de ton serveur>:8443`, tape le code d'installation,
choisis ton modèle, et dis bonjour. Le [guide](docs/guide.fr.md#installation) a
tous les détails : prérequis, réglages, voix, sauvegarde, mises à jour.

### L'avertissement du navigateur

La première fois, ton navigateur dit que la connexion n'est pas privée. C'est
normal : la page est chiffrée avec un certificat fait par ton propre serveur.
Continue, ou installe le certificat une fois sur chaque appareil :
[le guide explique comment](docs/guide.fr.md#lavertissement-du-navigateur), pour
Android, iPhone, Windows, macOS et Linux.

## Comment ça marche

```mermaid
flowchart LR
    you(["Toi, au clavier ou à la voix"]) --> edge["Page web<br/>(HTTPS)"]
    edge --> core["<b>Cœur</b><br/>discussion, mémoire,<br/>personnes, décisions"]
    core --> db[("Base de données")]
    core --> sandbox["<b>Bac à sable</b><br/>lance les outils<br/>qu'il écrit"]
    core --> gate["<b>Gardien</b><br/>coffre, seule<br/>sortie"]
    gate --> ai["Le modèle d'IA<br/>que tu as choisi"]
    gate --> home["Tes appareils,<br/>Home Assistant"]
    gate --> speech["La parole,<br/>sur ta machine"]
```

Le cœur, qui réfléchit, n'a pas accès à Internet et ne voit jamais une clé. Le
gardien, qui tient les clés, est la seule sortie. Quand tu demandes quelque chose, le
code décide d'abord ; quand il n'a pas de règle, un appel à part à l'IA, le juge,
dit : fais, demande d'abord, ou ne fais pas.

**Ce qui sort de chez toi :** ce que tu écris est envoyé au fournisseur d'IA que tu
choisis, comme avec tout service d'IA. Avec un modèle à toi, ça reste chez toi.

## Où en est le projet

MyDomo est **jeune et en développement actif** (0.19). Il marche de bout en bout et
des milliers de tests automatiques le couvrent, mais il n'a pas encore vécu des
mois dans une vraie maison. Attends-toi à des défauts et à des changements d'une
version à l'autre, et n'en fais pas le seul moyen d'ouvrir ta porte.

- **Marche aujourd'hui :** la discussion, la mémoire et les rappels, la maison et
  ses accès, la voix dans le navigateur, Home Assistant, les outils qu'il se crée.
- **En cours :** la vitesse. Il doit répondre et agir aussi vite que quelqu'un qui
  est dans la pièce.

Si l'idée te parle, **mets une étoile au dépôt** pour la suivre, et
[ouvre une issue](https://github.com/Kylian-MB/mydomo/issues) pour dire ce que tu
lui demanderais en premier. Ça aide vraiment à choisir la suite.

## En savoir plus

| | |
| --- | --- |
| [Le guide](docs/guide.fr.md) | Installer, utiliser et tout comprendre, en détail |
| [Sécurité](SECURITY.md) | Signaler un problème, et ce que la voix garde (en anglais) |
| [Architecture](docs/architecture.md) | Ce que le code fait aujourd'hui |
| [Décisions](docs/decisions/README.md) | Pourquoi Domo est comme il est, une page par choix |
| [Contribuer](CONTRIBUTING.md) | Proposer un changement, sans permission à demander (en anglais) |

## Licence

[MIT](LICENSE). Sers-t'en, change-le, fais-en le tien.
