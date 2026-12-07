# Appel direct ou programme : un mélange, pour aller vite avec peu de tokens

Décidé le 2026-12-05. État : en vigueur ; l'appel direct et la mesure des deux voies : construits à
l'étape 2 de la restructuration (0.18.0) ; garder un programme qui a marché comme appel direct : pas
encore.

## Tes mots

> « Question: n'y a t'il pas moyen de faire un mélange des 2 ? Je te laisse décider, le but étant qu'il
> soit le plus rapide possible tout en consommant le moins de token possible. » (2026-12-05)

## Ce que ça veut dire

Deux buts : le plus rapide possible, et le moins de tokens possible. Le choix fait pour toi :

- un geste simple est un appel direct. « Allume le salon » ;
- dès qu'il faut lire, puis choisir, puis agir, c'est un programme : un seul passage par le modèle au
  lieu de trois. « Éteins tout sauf la chambre » ;
- peu d'outils sont proposés en appel direct (huit au plus) et c'est Domo qui les choisit, d'après ce
  qu'il utilise. Le reste de la bibliothèque ne pèse qu'une ligne par outil ;
- un programme qui a marché se garde : la fois suivante, c'est un appel direct ;
- le code note le temps et les tokens de chaque voie, pour que Domo apprenne laquelle est la meilleure
  chez toi.

## Où ça se voit

- `docs/superpowers/specs/2026-12-05-etape-2-la-maison-et-la-bibliotheque-design.md`, partie 3.1.
- `tools/program_run.py` (un programme écrit sur le moment), `madetools/offered.py` (huit outils au
  plus proposés pour un appel direct), la table `request_ways` (le temps et les tokens de chaque voie).
