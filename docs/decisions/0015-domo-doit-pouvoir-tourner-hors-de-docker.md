# Domo doit pouvoir tourner hors de Docker

Décidé le 2026-11-18. État : plus tard.

## Ce que ça veut dire

Tu as un projet pour plus tard : que Domo tourne dans Docker, mais aussi comme une application installée
sur un serveur Linux ou Windows.

- Ce n'est pas un chantier ouvert. Rien n'est construit avant que tu le demandes.
- D'ici là, on ne lie pas la conception à Docker plus qu'il ne faut : le cœur, le gardien et le bac à
  sable restent des services qui se parlent, pas des détails d'un fichier Compose.
- Tu l'as dit à propos d'une question restée ouverte : le gardien atteint-il les appareils de la maison
  depuis Docker sur Windows ? Une installation directe réglerait ce point.

## Où ça se voit

- `compose.yaml` : la seule façon de lancer Domo aujourd'hui.
- `docs/architecture.md`, partie 2 : les services et ce que chacun peut joindre.
