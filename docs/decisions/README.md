# Décisions

Une page courte par décision de toi qui tient toujours : le jour, tes mots, ce que ça veut dire, où ça
se voit. Ce qui est vrai dans le code aujourd'hui est dans
[`../architecture.md`](../architecture.md) ; les conceptions d'avant le 2026-12-02 sont dans
[`../history/`](../history/).

Les chemins courts (`policy/barrier.py`) partent de `packages/domo-core/src/domo_core/` ;
`domo_gatekeeper/…` part de `packages/domo-gatekeeper/src/`. Une décision qui en change une autre garde
une seule page, avec une ligne « Remplace ». Les pages 0031 et 0032 ont été écrites après coup, le
2026-12-06 : leur numéro ne suit pas leur date.

| N° | Décision | Date | État |
|---|---|---|---|
| [0001](0001-domo-demarre-sans-rien-et-apprend-tout.md) | Domo démarre sans rien et apprend tout | 2026-10-29 | en vigueur |
| [0002](0002-domo-parle-simplement-et-ecrit-tout.md) | Domo parle avec des mots simples et écrit lui-même ce que tu lis | 2026-10-29 | en vigueur |
| [0003](0003-ce-qu-un-humain-peut-faire-domo-doit-pouvoir-le-faire.md) | Ce qu'un humain peut faire, Domo doit pouvoir le faire | 2026-10-30 | en vigueur ; les achats, les appels et le navigateur piloté : plus tard |
| [0004](0004-un-oui-est-une-intention-une-demande-comprise-est-faite.md) | Un oui est une intention, et une demande comprise est faite | 2026-10-30 | en vigueur |
| [0005](0005-le-code-garde-le-socle-le-reste-est-le-jugement-de-domo.md) | Le code garde le socle, le reste est le jugement de Domo | 2026-10-30 | en vigueur |
| [0006](0006-a-la-voix-domo-reconnait-qui-parle.md) | À la voix, Domo reconnaît qui parle et agit avec ses droits | 2026-10-31 | en vigueur |
| [0007](0007-tu-donnes-la-cle-domo-choisit-le-modele.md) | Tu donnes le fournisseur et la clé, Domo choisit le modèle | 2026-10-31 | en vigueur |
| [0008](0008-plusieurs-actions-dans-une-phrase.md) | Plusieurs actions dans une phrase sont toutes faites, dans l'ordre | 2026-11-01 | en vigueur |
| [0009](0009-le-role-de-proprietaire-se-transmet.md) | Le rôle de propriétaire se transmet | 2026-11-01 | en vigueur ; réclamer le rôle après un décès : plus tard |
| [0010](0010-les-outils-sont-a-domo.md) | Les outils sont à Domo | 2026-11-01 | en vigueur ; les skills venus d'ailleurs et les agents spécialisés : plus tard |
| [0011](0011-domo-prend-des-initiatives-et-percoit.md) | Domo prend des initiatives et perçoit sans qu'on lui parle | 2026-11-03 | en vigueur ; percevoir la maison : construit à l'étape 2 (0.18.0) ; micros des pièces et caméras : plus tard |
| [0012](0012-domo-gere-sa-memoire-et-juge-qui-croire.md) | Domo gère sa mémoire et juge qui croire | 2026-11-03 | en vigueur |
| [0013](0013-tout-peut-se-dire-la-voix-passe-d-abord-par-la-page.md) | Tout ce qu'une page montre peut se dire, et la voix passe d'abord par la page | 2026-11-11 | en vigueur ; l'application installée sur un ordinateur : plus tard |
| [0014](0014-domo-dit-je-et-chacun-peut-lui-donner-un-nom.md) | Domo dit « je », et chacun peut lui donner un nom | 2026-11-12 | en vigueur ; le mot de réveil à la voix : plus tard |
| [0015](0015-domo-doit-pouvoir-tourner-hors-de-docker.md) | Domo doit pouvoir tourner hors de Docker | 2026-11-18 | plus tard |
| [0016](0016-une-application-android-pour-parler-a-domo.md) | Une application Android pour parler à Domo, qui écoute pour apprendre | 2026-11-22 | plus tard (après la restructuration) |
| [0017](0017-domo-juge-d-apres-ce-qu-il-sait.md) | Domo juge d'après ce qu'il sait, avant de demander quoi que ce soit | 2026-11-23 | en vigueur |
| [0018](0018-domo-cree-les-personnes-et-les-roles.md) | Domo crée lui-même les personnes et les rôles | 2026-11-23 | en vigueur ; ce qu'il entendra par les micros des pièces : plus tard |
| [0019](0019-domo-sait-d-ou-vient-chaque-texte.md) | Domo sait d'où vient chaque texte et pèse sa source | 2026-11-26 | en vigueur |
| [0020](0020-domo-repond-pendant-qu-il-travaille-et-s-arrete-dans-une-urgence.md) | Domo répond pendant qu'il travaille, et s'arrête tout de suite dans une urgence | 2026-11-26 | en vigueur, à construire (après la restructuration) ; un verrou qui cède dans une urgence : étape 3 |
| [0021](0021-apres-ton-premier-essai-vite-vrai-discret.md) | Après ton premier essai réel : vite, vrai, discret | 2026-11-27 | en vigueur |
| [0022](0022-la-restructuration-passe-avant-tout-le-reste.md) | La restructuration passe avant tout le reste | 2026-12-02 | en vigueur (étapes 1 et 2 finies) |
| [0023](0023-les-droits-partent-de-ce-que-la-personne-peut-faire-de-ses-mains.md) | Les droits partent de ce que la personne peut déjà faire de ses mains | 2026-12-02 | en vigueur, construit à l'étape 3 de la restructuration (0.19.0) |
| [0024](0024-a-distance-c-est-domo-qui-juge.md) | À distance, c'est Domo qui juge | 2026-12-02 | en vigueur, construit à l'étape 3 de la restructuration (0.19.0) |
| [0025](0025-pas-de-serveur-mcp-les-outils-en-mode-code.md) | Pas de serveur MCP : les outils sont une bibliothèque appelée en « mode code » | 2026-12-02 | en vigueur, construit à l'étape 2 de la restructuration (0.18.0) |
| [0026](0026-le-jugement-a-trois-vitesses.md) | Le jugement se fait à trois vitesses | 2026-12-02 | en vigueur ; le code et le juge : construits à l'étape 3 (0.19.0) ; le réflexe : étape 4 |
| [0027](0027-seulement-ce-qui-te-sert-sur-le-nouveau-tour.md) | « Seulement ce qui te sert » se construit sur le nouveau tour | 2026-12-02 | en vigueur, à construire (étape 4 de la restructuration) |
| [0028](0028-appel-direct-ou-programme-un-melange.md) | Appel direct ou programme : un mélange, pour aller vite avec peu de tokens | 2026-12-05 | en vigueur ; construit à l'étape 2 (0.18.0), sauf garder un programme qui a marché comme appel direct |
| [0029](0029-domo-garde-sa-version-d-un-outil-de-depart.md) | Domo garde sa version d'un outil de départ | 2026-12-05 | en vigueur, construit à l'étape 2 de la restructuration (0.18.0) |
| [0030](0030-un-enfant-et-ce-qui-peut-blesser-domo-juge.md) | Un enfant et ce qui peut blesser : Domo juge | 2026-12-06 | en vigueur, construit à l'étape 3 de la restructuration (0.19.0) |
| [0031](0031-domo-donne-des-acces-par-des-roles.md) | Domo donne des accès par des rôles | 2026-11-24 | en vigueur |
| [0032](0032-rien-n-est-converti-tant-que-rien-n-est-installe.md) | Tant que rien n'est installé pour de vrai, rien n'est converti | 2026-11-03 | en vigueur, jusqu'à ta première installation réelle |
| [0033](0033-le-projet-livre-des-moyens-domo-cree-ses-connexions.md) | Le projet livre des moyens, Domo crée ses connexions | 2026-12-06 | en vigueur ; le début construit à l'étape 2 (0.18.0), le chantier après ton essai ; les outils partagés : plus tard |
| [0034](0034-la-liste-de-ce-qui-peut-blesser-est-a-domo.md) | La liste de ce qui peut blesser est à Domo | 2026-12-08 | en vigueur, construit à l'étape 3 de la restructuration (0.19.0) |
| [0035](0035-ce-qui-ouvre-la-maison-suit-la-maison.md) | Ce qui ouvre la maison suit la maison | 2026-12-08 | en vigueur ; la clé « sur place » construite à l'étape 3 (0.19.0), la question posée une fois : étape 4 |
