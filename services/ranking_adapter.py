"""Pont entre Supabase et scoring_service (Option A : agrégats organisateur).

L'organisateur ne peut pas lire les notes individuelles des jurés (RLS). Ce module
n'utilise donc que les agrégats exposés par les fonctions SQL :
- pitch_criterion_summary (sql/organizer_rankings.sql) : moyenne par pitch et par critère ;
- pitch_score_summary (sql/organizer_aggregates.sql) : nombre de jurés par pitch.

Le score officiel est recalculé à partir des moyennes par critère avec les mêmes
règles que scoring_service (barème, validation 0 <= note <= max_score, pondération).
Le départage suit PR #16 : score décroissant, puis nom d'équipe insensible à la casse
puis pitch_id croissant.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from services import supabase_client
from services.scoring_service import (
    RANK_PRECISION,
    SCORE_SCALE,
    RubricCriterion,
    criteria_from_rows,
    validate_score,
)


def fetch_ranking_inputs(client: Any, hackathon_id: str) -> dict[str, Any]:
    """Lit critères, pitchs et agrégats via le client organisateur (RLS appliquée)."""
    rubric_rows = supabase_client.fetch_rubrics(client, hackathon_id)
    pitch_rows = supabase_client.fetch_pitches(client, hackathon_id)
    criterion_averages = supabase_client.fetch_criterion_summary(client, hackathon_id)
    evaluator_counts = supabase_client.fetch_score_summary(client, hackathon_id)
    return {
        'criteria': criteria_from_rows(rubric_rows),
        'pitches': pitch_rows,
        'criterion_averages': criterion_averages,
        'evaluator_counts': evaluator_counts,
    }


def pitch_score_from_averages(
    criteria: Sequence[RubricCriterion],
    averages: Mapping[str, float],
) -> float | None:
    """Score sur 100 à partir des moyennes par critère (rubric_id -> moyenne brute).

    Retourne None si un critère n'a aucune note ou si la somme des poids est nulle.
    """
    total_weight = sum(criterion.weight for criterion in criteria)
    if total_weight <= 0:
        return None
    weighted_sum = 0.0
    for criterion in criteria:
        key = str(criterion.id)
        if key not in averages:
            return None
        value = validate_score(criterion, averages[key])
        weighted_sum += (value / criterion.max_score) * criterion.weight
    score = weighted_sum / total_weight * SCORE_SCALE
    if not 0 <= score <= SCORE_SCALE:
        raise ValueError('Score hors échelle pour un pitch : {}'.format(score))
    return score


def build_organizer_ranking(client: Any, hackathon_id: str) -> dict[str, Any]:
    """Classement prêt pour Streamlit, à partir des seuls agrégats."""
    inputs = fetch_ranking_inputs(client, hackathon_id)
    criteria: list[RubricCriterion] = inputs['criteria']
    if not criteria:
        raise supabase_client.SupabaseServiceError('Aucun critère défini pour ce hackathon.')

    scored: list[dict[str, Any]] = []
    for pitch in inputs['pitches']:
        pitch_id = str(pitch['id'])
        team_name = str(pitch.get('team_name') or '')
        title = str(pitch.get('title') or '')
        averages = inputs['criterion_averages'].get(pitch_id, {})
        score = pitch_score_from_averages(criteria, averages)
        counts = inputs['evaluator_counts'].get(pitch_id, {})
        scored.append(
            {
                'pitch_id': pitch_id,
                'team_name': team_name,
                'title': title,
                'score': score,
                'evaluators': int(counts.get('evaluators', 0)),
                'criteria': [
                    {
                        'criterion_id': str(criterion.id),
                        'name': criterion.name,
                        'max_score': criterion.max_score,
                        'average': round(averages[str(criterion.id)], 2)
                        if str(criterion.id) in averages
                        else None,
                    }
                    for criterion in criteria
                ],
            }
        )

    # Score décroissant, puis nom d'équipe (insensible à la casse), puis pitch_id.
    # Les pitchs sans score officiel vont après, dans le même ordre de départage.
    scored.sort(
        key=lambda row: (
            0 if row['score'] is not None else 1,
            -round(row['score'], RANK_PRECISION) if row['score'] is not None else 0.0,
            row['team_name'].casefold(),
            row['pitch_id'],
        )
    )

    rows: list[dict[str, Any]] = []
    position = 0
    for row in scored:
        if row['score'] is not None:
            position += 1
            rank: int | None = position
        else:
            rank = None
        rows.append(
            {
                'rank': rank,
                'pitch_id': row['pitch_id'],
                'team_name': row['team_name'],
                'title': row['title'],
                'final_score': round(row['score'], 2) if row['score'] is not None else None,
                'evaluators': row['evaluators'],
                'criteria': row['criteria'],
            }
        )

    return {
        'hackathon_id': str(hackathon_id),
        'criteria': [
            {'id': str(c.id), 'name': c.name, 'weight': c.weight, 'max_score': c.max_score} for c in criteria
        ],
        'rows': rows,
        'ranked_count': position,
        'unranked_count': len(rows) - position,
    }


def ranking_table_for_streamlit(ranking: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Vue plate (une ligne par pitch) pour st.dataframe."""
    table: list[dict[str, Any]] = []
    for row in ranking['rows']:
        line: dict[str, Any] = {
            'Rang': row['rank'] if row['rank'] is not None else '-',
            'Équipe': row['team_name'],
            'Titre': row['title'],
            'Score final (/100)': row['final_score'] if row['final_score'] is not None else '-',
            'Jurés': row['evaluators'],
        }
        for criterion in row['criteria']:
            line[criterion['name']] = criterion['average'] if criterion['average'] is not None else '-'
        table.append(line)
    return table


format_ranking_for_display = ranking_table_for_streamlit
