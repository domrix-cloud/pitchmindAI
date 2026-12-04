# Méthodologie de notation et de classement

Ce document décrit les règles de calcul des notes des jurés, des agrégats par pitch et du classement global de PitchMind AI. Le code de référence est `services/scoring_service.py`, testé dans `tests/test_scoring_service.py`.

## 1. Notions de base

- **Critère** : un élément du barème (ex. Innovation, Faisabilité). Chaque critère a un **poids** (`weight` ≥ 0) et un **barème maximal** (`max_score` > 0).
- **Note** : une note donnée par un juré à un critère pour un pitch. Elle doit respecter `0 ≤ note ≤ max_score`.
- **Échelles mixtes** : les critères peuvent avoir des barèmes différents (/5, /10, /20). Chaque note est d'abord ramenée à une proportion de son barème, ce qui rend les critères comparables.

## 2. Validation des notes

- Une note hors de `[0, max_score]` provoque une erreur explicite (`ValueError`). Elle n'est jamais tronquée silencieusement.
- Une note qui n'est pas un nombre fini (NaN, infini, texte, booléen) est refusée.
- Un barème nul ou négatif, ou un poids négatif, est refusé à la création du critère.
- Deux évaluations du même juré pour le même pitch provoquent une erreur.

## 3. Score d'un juré sur 100

Formule :

    score_juré = somme( (note_i / max_score_i) × poids_i ) / somme(poids_i) × 100

Exemple : critères Innovation (/5, poids 1), Faisabilité (/10, poids 2), Présentation (/20, poids 1), notes 4, 5 et 10.

- (4/5) × 1 = 0,8
- (5/10) × 2 = 1,0
- (10/20) × 1 = 0,5
- Total = 2,3 ; somme des poids = 4 ; score = 2,3 / 4 × 100 = **57,5**

Cas particuliers :

- **Poids nul sur un critère** : le critère ne compte pas dans le score. Il ne compte pas non plus dans la somme des poids.
- **Somme des poids nulle** : aucun score n'est calculable (valeur `None`). Un avertissement est émis.
- **Critère manquant ou sans note** : l'évaluation du juré est incomplète (voir section 4).

## 4. Évaluation complète ou incomplète

Une évaluation est **complète** si chaque critère du barème a une note valide pour ce pitch. Une note absente ou vide compte comme manquante.

Règle appliquée : une évaluation **incomplète est exclue du score officiel** du pitch. Elle reste comptée dans le nombre de jurés (total et incomplets), et un avertissement est affiché. Le système ne calcule pas de score partiel, afin qu'un pitch ne soit pas avantagé ou pénalisé par des critères non notés.

## 5. Agrégats par pitch

Pour un pitch, seules les évaluations complètes sont utilisées :

- **Score officiel** : moyenne arithmétique des scores complets des jurés, sur 100.
- **Écart-type** : écart-type d'échantillon (n − 1) des scores complets. Il mesure le désaccord entre jurés (plus il est élevé, moins les jurés sont d'accord). Il n'est pas calculé avec moins de deux jurés complets.
- **Détail par critère** : pour chaque critère, la moyenne brute (sur le barème du critère) et la moyenne normalisée (sur 100), calculées sur les jurés complets.
- **Effectifs** : nombre total de jurés ayant évalué le pitch, nombre de jurés complets, nombre de jurés incomplets.

Exemple : deux jurés complets à 57,5 et 100 donnent un score officiel de 78,75 et un écart-type d'environ 30,05.

## 6. Classement global

- Les pitchs sont classés par **score officiel décroissant**.
- Un pitch sans aucun juré complet n'a pas de rang. Il apparaît après les pitchs classés, avec la mention « Non évalué ».
- **Départage des égalités** (dans l'ordre) :
  1. Moyenne normalisée du critère le plus pondéré, décroissante. Si plusieurs critères ont le même poids le plus élevé, le critère est choisi par identifiant.
  2. Titre du pitch, insensible à la casse, par ordre alphabétique.
  3. Identifiant du pitch.
- Le résultat ne dépend pas de l'ordre d'entrée des données : le même jeu de données donne toujours le même classement.

## 7. Confidentialité

- Les notes individuelles des jurés ne sont jamais exposées à l'organisateur. Il ne voit que les agrégats (moyennes, écarts-type, effectifs).
- Chaque juré peut consulter ses propres notes.

## 8. Précision

Les scores sont calculés en nombres à virgule flottante. Le classement arrondit les scores à 6 décimales pour la comparaison, afin d'éviter les faux écarts dus aux erreurs d'arrondi. L'affichage arrondit ensuite à 2 décimales.

## 9. Intégration

- Le module `services/scoring_service.py` ne dépend ni de Streamlit ni de Supabase.
- La fonction `criteria_from_rows` convertit les lignes de la table `rubrics` en critères de calcul, avec les valeurs par défaut de l'application (poids 1, barème 5) si un champ est vide.
