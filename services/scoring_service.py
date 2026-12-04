"""Règles de notation et de classement de PitchMind AI (sans dépendance externe).

Ce module ne dépend ni de Streamlit ni de Supabase : toutes les fonctions sont
déterministes et testables isolément. Chaque note est saisie sur l'échelle propre
à son critère (0 à max_score). Les résultats sont exprimés sur 100.
Voir docs/SCORING_METHODOLOGY.md pour la méthode complète.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

SCORE_SCALE = 100.0
RANK_PRECISION = 6


# ---------- Structures de données ----------


@dataclass(frozen=True)
class RubricCriterion:
    """Critère d'évaluation : poids relatif et barème maximal."""

    id: str
    name: str
    weight: float
    max_score: float

    def __post_init__(self) -> None:
        if not _is_finite_number(self.weight) or self.weight < 0:
            raise ValueError('Poids invalide pour le critère « {} » : {}'.format(self.name, self.weight))
        if not _is_finite_number(self.max_score) or self.max_score <= 0:
            raise ValueError('Barème invalide pour le critère « {} » : {}'.format(self.name, self.max_score))


@dataclass(frozen=True)
class JurorEvaluation:
    """Notes brutes d'un juré pour un pitch : criterion_id -> note."""

    juror_id: str
    pitch_id: str
    scores: Mapping[Any, Any]


@dataclass(frozen=True)
class CriterionAggregate:
    """Moyennes d'un critère sur les jurés ayant complété l'évaluation."""

    criterion_id: str
    name: str
    weight: float
    max_score: float
    raw_average: float | None
    normalized_average: float | None
    evaluator_count: int


@dataclass(frozen=True)
class PitchScoreResult:
    """Agrégat d'un pitch. Aucune note individuelle n'est exposée."""

    pitch_id: str
    score: float | None
    std_dev: float | None
    juror_total: int
    juror_complete: int
    juror_incomplete: int
    criteria: tuple[CriterionAggregate, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class PitchInput:
    """Données d'entrée du classement pour un pitch."""

    pitch_id: str
    title: str
    criteria: Sequence[RubricCriterion]
    evaluations: Sequence[JurorEvaluation]


@dataclass(frozen=True)
class RankingEntry:
    """Une ligne du classement. rank vaut None si le pitch n'a pas de score officiel."""

    rank: int | None
    pitch_id: str
    title: str
    aggregate: PitchScoreResult


@dataclass(frozen=True)
class RankingResult:
    entries: tuple[RankingEntry, ...]

    @property
    def ranked(self) -> tuple[RankingEntry, ...]:
        return tuple(entry for entry in self.entries if entry.rank is not None)

    @property
    def unranked(self) -> tuple[RankingEntry, ...]:
        return tuple(entry for entry in self.entries if entry.rank is None)


# ---------- Helpers internes ----------


def _is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _normalized_scores(scores: Mapping[Any, Any]) -> dict[str, Any]:
    return {str(key): value for key, value in scores.items()}


def _check_criteria(criteria: Sequence[RubricCriterion]) -> None:
    if not criteria:
        raise ValueError('Aucun critère fourni.')
    ids = [str(criterion.id) for criterion in criteria]
    if len(ids) != len(set(ids)):
        raise ValueError('Identifiants de critères en double.')


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _top_weight_criterion(criteria: Sequence[RubricCriterion]) -> RubricCriterion:
    """Critère au poids le plus élevé ; à poids égal, ordre par identifiant."""
    return sorted(criteria, key=lambda criterion: (-criterion.weight, str(criterion.id)))[0]


def _top_average(criteria: Sequence[RubricCriterion], aggregate: PitchScoreResult) -> float | None:
    top_id = str(_top_weight_criterion(criteria).id)
    for criterion_aggregate in aggregate.criteria:
        if criterion_aggregate.criterion_id == top_id:
            return criterion_aggregate.normalized_average
    return None


# ---------- Validation ----------


def validate_score(criterion: RubricCriterion, score: Any) -> float:
    """Vérifie que la note est un nombre fini et que 0 <= score <= max_score."""
    if not _is_finite_number(score):
        raise ValueError('Note invalide pour le critère « {} » : {!r}'.format(criterion.name, score))
    value = float(score)
    if value < 0 or value > criterion.max_score:
        raise ValueError(
            'Note {} hors barème pour le critère « {} » : attendu entre 0 et {}.'.format(
                value, criterion.name, criterion.max_score
            )
        )
    return value


def missing_criteria(criteria: Sequence[RubricCriterion], scores: Mapping[Any, Any]) -> tuple[str, ...]:
    """Identifiants des critères sans note (absents ou égaux à None)."""
    normalized = _normalized_scores(scores)
    return tuple(str(criterion.id) for criterion in criteria if normalized.get(str(criterion.id)) is None)


def is_evaluation_complete(criteria: Sequence[RubricCriterion], scores: Mapping[Any, Any]) -> bool:
    """True si chaque critère requis a une note valide. Une note invalide lève ValueError."""
    _check_criteria(criteria)
    normalized = _normalized_scores(scores)
    for criterion in criteria:
        value = normalized.get(str(criterion.id))
        if value is None:
            return False
        validate_score(criterion, value)
    return True


# ---------- Calcul du score ----------


def compute_juror_normalized_score(criteria: Sequence[RubricCriterion], scores: Mapping[Any, Any]) -> float | None:
    """Score d'un juré sur 100 : sum((score / max_score) * weight) / sum(weight) * 100.

    Retourne None si un critère manque ou si la somme des poids est nulle.
    """
    _check_criteria(criteria)
    weight_sum = sum(criterion.weight for criterion in criteria)
    if weight_sum <= 0:
        return None
    if not is_evaluation_complete(criteria, scores):
        return None
    normalized = _normalized_scores(scores)
    weighted_sum = 0.0
    for criterion in criteria:
        value = validate_score(criterion, normalized[str(criterion.id)])
        weighted_sum += (value / criterion.max_score) * criterion.weight
    return weighted_sum / weight_sum * SCORE_SCALE


def compute_pitch_aggregates(
    pitch_id: str,
    criteria: Sequence[RubricCriterion],
    evaluations: Sequence[JurorEvaluation],
) -> PitchScoreResult:
    """Agrège les évaluations d'un pitch.

    Seuls les jurés ayant complété tous les critères entrent dans le score officiel.
    Le score est la moyenne arithmétique des scores complets sur 100. L'écart-type
    est un écart-type d'échantillon (n - 1), calculé à partir de deux jurés.
    """
    _check_criteria(criteria)
    pid = str(pitch_id)
    own = [evaluation for evaluation in evaluations if str(evaluation.pitch_id) == pid]
    juror_ids = [str(evaluation.juror_id) for evaluation in own]
    if len(juror_ids) != len(set(juror_ids)):
        raise ValueError('Évaluation en double pour un même juré sur le pitch {}.'.format(pid))

    total_weight = sum(criterion.weight for criterion in criteria)
    warnings: list[str] = []
    complete_scores: list[float] = []
    raw: dict[str, list[float]] = {str(criterion.id): [] for criterion in criteria}
    normalized: dict[str, list[float]] = {str(criterion.id): [] for criterion in criteria}
    incomplete = 0

    for evaluation in own:
        scores = _normalized_scores(evaluation.scores)
        if missing_criteria(criteria, scores):
            incomplete += 1
            continue
        if total_weight <= 0:
            continue
        score = compute_juror_normalized_score(criteria, scores)
        if score is None:
            incomplete += 1
            continue
        complete_scores.append(score)
        for criterion in criteria:
            value = validate_score(criterion, scores[str(criterion.id)])
            raw[str(criterion.id)].append(value)
            normalized[str(criterion.id)].append(value / criterion.max_score * SCORE_SCALE)

    count = len(complete_scores)
    score_mean = sum(complete_scores) / count if count else None
    std_dev = statistics.stdev(complete_scores) if count >= 2 else None

    aggregates = tuple(
        CriterionAggregate(
            criterion_id=str(criterion.id),
            name=criterion.name,
            weight=criterion.weight,
            max_score=criterion.max_score,
            raw_average=_mean(raw[str(criterion.id)]),
            normalized_average=_mean(normalized[str(criterion.id)]),
            evaluator_count=len(raw[str(criterion.id)]),
        )
        for criterion in criteria
    )

    if not own:
        warnings.append('Aucune évaluation pour ce pitch.')
    if total_weight <= 0:
        warnings.append('Somme des poids nulle : aucun score calculable.')
    if incomplete:
        warnings.append(
            '{} juré(s) ont une évaluation incomplète et sont exclus du score officiel.'.format(incomplete)
        )
    if own and total_weight > 0 and count == 0:
        warnings.append('Aucune évaluation complète : score non calculé.')
    if count == 1:
        warnings.append('Un seul juré a complété l’évaluation : écart-type non calculé.')

    return PitchScoreResult(
        pitch_id=pid,
        score=score_mean,
        std_dev=std_dev,
        juror_total=len(own),
        juror_complete=count,
        juror_incomplete=incomplete,
        criteria=aggregates,
        warnings=tuple(warnings),
    )


# ---------- Classement ----------


def _ranking_key(
    title: str,
    pitch_id: str,
    aggregate: PitchScoreResult,
    top_average: float | None,
) -> tuple[Any, ...]:
    """Ordre : score décroissant, puis moyenne du critère le plus pondéré décroissante,
    puis titre (insensible à la casse), puis identifiant du pitch.
    Les pitchs sans score officiel viennent après, dans le même ordre de départage.
    """
    name_key = (title or '').casefold()
    if aggregate.score is None:
        return (1, 0.0, math.inf, name_key, pitch_id)
    top_key = -round(top_average, RANK_PRECISION) if top_average is not None else math.inf
    return (0, -round(aggregate.score, RANK_PRECISION), top_key, name_key, pitch_id)


def compute_global_ranking(pitches: Sequence[PitchInput]) -> RankingResult:
    """Classement déterministe de tous les pitchs, indépendant de l'ordre d'entrée."""
    ids = [str(pitch.pitch_id) for pitch in pitches]
    if len(ids) != len(set(ids)):
        raise ValueError('Identifiants de pitch en double.')

    scored: list[tuple[tuple[Any, ...], PitchInput, PitchScoreResult]] = []
    for pitch in pitches:
        aggregate = compute_pitch_aggregates(pitch.pitch_id, pitch.criteria, pitch.evaluations)
        top_average = _top_average(pitch.criteria, aggregate)
        key = _ranking_key(pitch.title, str(pitch.pitch_id), aggregate, top_average)
        scored.append((key, pitch, aggregate))
    scored.sort(key=lambda item: item[0])

    entries: list[RankingEntry] = []
    position = 0
    for _, pitch, aggregate in scored:
        rank: int | None = None
        if aggregate.score is not None:
            position += 1
            rank = position
        entries.append(
            RankingEntry(
                rank=rank,
                pitch_id=str(pitch.pitch_id),
                title=pitch.title,
                aggregate=aggregate,
            )
        )
    return RankingResult(entries=tuple(entries))


def criteria_from_rows(rows: Sequence[Mapping[str, Any]]) -> list[RubricCriterion]:
    """Convertit les lignes de la table rubrics (dict) en RubricCriterion.

    Les valeurs absentes ou nulles prennent les défauts de l'application (poids 1, barème 5).
    """
    criteria: list[RubricCriterion] = []
    for row in rows:
        weight = row.get('weight')
        max_score = row.get('max_score')
        criteria.append(
            RubricCriterion(
                id=str(row['id']),
                name=str(row.get('name') or ''),
                weight=float(weight) if weight is not None else 1.0,
                max_score=float(max_score) if max_score is not None else 5.0,
            )
        )
    return criteria
