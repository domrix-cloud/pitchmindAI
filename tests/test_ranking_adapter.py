"""Unit tests for services/ranking_adapter.py (no Supabase access; inputs are stubbed)."""

from __future__ import annotations

import pytest

from services import ranking_adapter as ra
from services.scoring_service import RubricCriterion

C1 = RubricCriterion(id='c1', name='Innovation', weight=1.0, max_score=5.0)
C2 = RubricCriterion(id='c2', name='Pitch', weight=1.0, max_score=10.0)
CRITERIA = [C1, C2]


def _ranking(monkeypatch, pitches, averages, counts=None):
    """Run build_organizer_ranking with stubbed fetch results."""
    monkeypatch.setattr(
        ra,
        'fetch_ranking_inputs',
        lambda client, hackathon_id: {
            'criteria': CRITERIA,
            'pitches': pitches,
            'criterion_averages': averages,
            'evaluator_counts': counts or {},
        },
    )
    return ra.build_organizer_ranking(client=None, hackathon_id='h1')


def _pitch(pid, team, title=None):
    return {'id': pid, 'team_name': team, 'title': title or team + ' project'}


# ---------- Score computation and bounds ----------


def test_full_marks_gives_100():
    assert ra.pitch_score_from_averages(CRITERIA, {'c1': 5.0, 'c2': 10.0}) == pytest.approx(100.0)


def test_zero_gives_zero():
    assert ra.pitch_score_from_averages(CRITERIA, {'c1': 0.0, 'c2': 0.0}) == pytest.approx(0.0)


def test_weighted_score_uses_normalised_averages():
    crit = [RubricCriterion(id='a', name='A', weight=3.0, max_score=4.0), RubricCriterion(id='b', name='B', weight=1.0, max_score=10.0)]
    # (2/4)*3 + (5/10)*1 = 2.0 over total weight 4 -> 50.0
    assert ra.pitch_score_from_averages(crit, {'a': 2.0, 'b': 5.0}) == pytest.approx(50.0)


def test_average_above_max_score_is_rejected():
    with pytest.raises(ValueError):
        ra.pitch_score_from_averages(CRITERIA, {'c1': 5.01, 'c2': 10.0})


def test_negative_average_is_rejected():
    with pytest.raises(ValueError):
        ra.pitch_score_from_averages(CRITERIA, {'c1': -0.1, 'c2': 10.0})


def test_non_finite_average_is_rejected():
    with pytest.raises(ValueError):
        ra.pitch_score_from_averages(CRITERIA, {'c1': float('nan'), 'c2': 10.0})


def test_boundary_values_are_accepted():
    assert ra.pitch_score_from_averages(CRITERIA, {'c1': 5.0, 'c2': 0.0}) == pytest.approx(50.0)


def test_missing_criterion_average_returns_none():
    assert ra.pitch_score_from_averages(CRITERIA, {'c1': 3.0}) is None


def test_zero_total_weight_returns_none():
    crit = [RubricCriterion(id='a', name='A', weight=0.0, max_score=5.0)]
    assert ra.pitch_score_from_averages(crit, {'a': 3.0}) is None


# ---------- Ranking order and tie-breaking ----------


def test_higher_score_ranks_first(monkeypatch):
    pitches = [_pitch('p1', 'Alpha'), _pitch('p2', 'Beta')]
    averages = {'p1': {'c1': 2.0, 'c2': 4.0}, 'p2': {'c1': 4.0, 'c2': 8.0}}
    result = _ranking(monkeypatch, pitches, averages)
    assert [row['pitch_id'] for row in result['rows']] == ['p2', 'p1']
    assert [row['rank'] for row in result['rows']] == [1, 2]


def test_tie_broken_by_team_name_case_insensitive(monkeypatch):
    pitches = [_pitch('p1', 'beta'), _pitch('p2', 'Alpha'), _pitch('p3', 'ALPHA-2')]
    same = {'c1': 3.0, 'c2': 6.0}
    averages = {'p1': same, 'p2': same, 'p3': same}
    result = _ranking(monkeypatch, pitches, averages)
    assert [row['team_name'] for row in result['rows']] == ['Alpha', 'ALPHA-2', 'beta']


def test_tie_with_same_team_name_broken_by_pitch_id(monkeypatch):
    pitches = [_pitch('p9', 'Team'), _pitch('p2', 'team'), _pitch('p5', 'TEAM')]
    same = {'c1': 3.0, 'c2': 6.0}
    averages = {'p9': same, 'p2': same, 'p5': same}
    result = _ranking(monkeypatch, pitches, averages)
    assert [row['pitch_id'] for row in result['rows']] == ['p2', 'p5', 'p9']


def test_score_takes_precedence_over_team_name(monkeypatch):
    pitches = [_pitch('p1', 'Aaa'), _pitch('p2', 'Zzz')]
    averages = {'p1': {'c1': 1.0, 'c2': 2.0}, 'p2': {'c1': 5.0, 'c2': 10.0}}
    result = _ranking(monkeypatch, pitches, averages)
    assert result['rows'][0]['pitch_id'] == 'p2'


def test_input_order_does_not_change_result(monkeypatch):
    pitches = [_pitch('p1', 'Gamma'), _pitch('p2', 'alpha'), _pitch('p3', 'Beta')]
    averages = {
        'p1': {'c1': 4.0, 'c2': 8.0},
        'p2': {'c1': 4.0, 'c2': 8.0},
        'p3': {'c1': 2.0, 'c2': 4.0},
    }
    forward = _ranking(monkeypatch, pitches, averages)
    backward = _ranking(monkeypatch, list(reversed(pitches)), averages)
    assert [r['pitch_id'] for r in forward['rows']] == [r['pitch_id'] for r in backward['rows']]


# ---------- Unranked and incomplete pitches ----------


def test_pitch_without_averages_is_unranked_and_listed_last(monkeypatch):
    pitches = [_pitch('p1', 'Aaa'), _pitch('p2', 'Bbb')]
    averages = {'p2': {'c1': 1.0, 'c2': 1.0}}
    result = _ranking(monkeypatch, pitches, averages)
    assert [r['pitch_id'] for r in result['rows']] == ['p2', 'p1']
    assert result['rows'][0]['rank'] == 1
    assert result['rows'][1]['rank'] is None
    assert result['rows'][1]['final_score'] is None


def test_partial_criterion_coverage_is_unranked(monkeypatch):
    pitches = [_pitch('p1', 'Solo')]
    averages = {'p1': {'c1': 5.0}}
    result = _ranking(monkeypatch, pitches, averages)
    assert result['rows'][0]['rank'] is None
    assert result['ranked_count'] == 0
    assert result['unranked_count'] == 1


def test_unranked_pitches_do_not_consume_ranks(monkeypatch):
    pitches = [_pitch('p1', 'A'), _pitch('p2', 'B'), _pitch('p3', 'C')]
    averages = {'p1': {'c1': 5.0, 'c2': 10.0}, 'p3': {'c1': 1.0, 'c2': 2.0}}
    result = _ranking(monkeypatch, pitches, averages)
    ranks = {r['pitch_id']: r['rank'] for r in result['rows']}
    assert ranks == {'p1': 1, 'p3': 2, 'p2': None}
    assert result['ranked_count'] == 2
    assert result['unranked_count'] == 1


def test_evaluator_count_defaults_to_zero(monkeypatch):
    result = _ranking(monkeypatch, [_pitch('p1', 'A')], {}, counts={})
    assert result['rows'][0]['evaluators'] == 0


def test_evaluator_count_is_reported(monkeypatch):
    result = _ranking(
        monkeypatch,
        [_pitch('p1', 'A')],
        {'p1': {'c1': 2.0, 'c2': 4.0}},
        counts={'p1': {'evaluators': 3}},
    )
    assert result['rows'][0]['evaluators'] == 3


def test_missing_criteria_raises(monkeypatch):
    monkeypatch.setattr(
        ra,
        'fetch_ranking_inputs',
        lambda client, hackathon_id: {
            'criteria': [],
            'pitches': [],
            'criterion_averages': {},
            'evaluator_counts': {},
        },
    )
    with pytest.raises(Exception):
        ra.build_organizer_ranking(client=None, hackathon_id='h1')


# ---------- Streamlit table ----------


def test_streamlit_table_shows_dash_for_unranked(monkeypatch):
    pitches = [_pitch('p1', 'A')]
    result = _ranking(monkeypatch, pitches, {})
    table = ra.ranking_table_for_streamlit(result)
    assert table[0]['Rang'] == '-'
    assert table[0]['Score final (/100)'] == '-'


def test_display_table_excludes_juror_identifiers():
    ranking = {
        'rows': [
            {
                'rank': 1,
                'pitch_id': 'pitch-id',
                'team_name': 'Équipe A',
                'title': 'Projet A',
                'final_score': 82.5,
                'evaluators': 2,
                'juror_id': 'juror-id',
                'juror_name': 'Jurée Exemple',
                'criteria': [{'name': 'Innovation', 'average': 4.1}],
            }
        ]
    }

    table = ra.format_ranking_for_display(ranking)

    assert table == [
        {
            'Rang': 1,
            'Équipe': 'Équipe A',
            'Titre': 'Projet A',
            'Score final (/100)': 82.5,
            'Jurés': 2,
            'Innovation': 4.1,
        }
    ]
