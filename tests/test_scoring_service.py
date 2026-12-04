import math

import pytest

from services.scoring_service import (
    JurorEvaluation,
    PitchInput,
    RubricCriterion,
    compute_global_ranking,
    compute_juror_normalized_score,
    compute_pitch_aggregates,
    criteria_from_rows,
    is_evaluation_complete,
    missing_criteria,
)

C1 = RubricCriterion(id='c1', name='Innovation', weight=1, max_score=5)
C2 = RubricCriterion(id='c2', name='Faisabilité', weight=2, max_score=10)
C3 = RubricCriterion(id='c3', name='Présentation', weight=1, max_score=20)
CRITERIA = [C1, C2, C3]


def ev(juror, pitch, scores):
    return JurorEvaluation(juror_id=juror, pitch_id=pitch, scores=scores)


# ---------- Calcul par juré ----------


def test_juror_score_mixed_scales_and_weights():
    # (4/5)*1 + (5/10)*2 + (10/20)*1 = 2.3 ; 2.3 / 4 * 100 = 57.5
    assert compute_juror_normalized_score(CRITERIA, {'c1': 4, 'c2': 5, 'c3': 10}) == pytest.approx(57.5)


def test_perfect_and_zero_scores():
    assert compute_juror_normalized_score(CRITERIA, {'c1': 5, 'c2': 10, 'c3': 20}) == pytest.approx(100.0)
    assert compute_juror_normalized_score(CRITERIA, {'c1': 0, 'c2': 0, 'c3': 0}) == pytest.approx(0.0)


def test_zero_weight_criterion_is_ignored_in_score():
    criteria = [
        RubricCriterion(id='a', name='A', weight=0, max_score=5),
        RubricCriterion(id='b', name='B', weight=1, max_score=5),
    ]
    assert compute_juror_normalized_score(criteria, {'a': 0, 'b': 5}) == pytest.approx(100.0)
    assert compute_juror_normalized_score(criteria, {'a': 5, 'b': 0}) == pytest.approx(0.0)


def test_zero_weight_sum_returns_none():
    criteria = [RubricCriterion(id='a', name='A', weight=0, max_score=5)]
    assert compute_juror_normalized_score(criteria, {'a': 3}) is None


def test_missing_criterion_returns_none():
    assert compute_juror_normalized_score(CRITERIA, {'c1': 4, 'c2': 5}) is None


def test_none_value_counts_as_missing():
    assert missing_criteria(CRITERIA, {'c1': 4, 'c2': 5, 'c3': None}) == ('c3',)
    assert compute_juror_normalized_score(CRITERIA, {'c1': 4, 'c2': 5, 'c3': None}) is None


def test_is_evaluation_complete():
    assert is_evaluation_complete(CRITERIA, {'c1': 0, 'c2': 0, 'c3': 0}) is True
    assert is_evaluation_complete(CRITERIA, {'c1': 0, 'c2': 0}) is False


def test_string_keys_from_database_are_accepted():
    assert compute_juror_normalized_score(CRITERIA, {'c1': 4, 'c2': 5, 'c3': 10}) == pytest.approx(57.5)


# ---------- Validation ----------


def test_score_above_max_raises_value_error():
    with pytest.raises(ValueError):
        compute_juror_normalized_score(CRITERIA, {'c1': 6, 'c2': 5, 'c3': 10})


def test_negative_score_raises_value_error():
    with pytest.raises(ValueError):
        compute_juror_normalized_score(CRITERIA, {'c1': -1, 'c2': 5, 'c3': 10})


def test_nan_score_raises_value_error():
    with pytest.raises(ValueError):
        compute_juror_normalized_score(CRITERIA, {'c1': math.nan, 'c2': 5, 'c3': 10})


def test_invalid_rubric_values_raise_value_error():
    with pytest.raises(ValueError):
        RubricCriterion(id='x', name='X', weight=1, max_score=0)
    with pytest.raises(ValueError):
        RubricCriterion(id='x', name='X', weight=-1, max_score=5)


def test_duplicate_juror_raises_value_error():
    evaluations = [ev('jA', 'p1', {'c1': 1, 'c2': 1, 'c3': 1}), ev('jA', 'p1', {'c1': 2, 'c2': 2, 'c3': 2})]
    with pytest.raises(ValueError):
        compute_pitch_aggregates('p1', CRITERIA, evaluations)


# ---------- Agrégats par pitch ----------


def test_pitch_aggregates_with_incomplete_juror():
    evaluations = [
        ev('jA', 'p1', {'c1': 4, 'c2': 5, 'c3': 10}),   # 57.5
        ev('jB', 'p1', {'c1': 5, 'c2': 10, 'c3': 20}),  # 100
        ev('jC', 'p1', {'c1': 3, 'c2': 5}),             # incomplet, exclu
    ]
    agg = compute_pitch_aggregates('p1', CRITERIA, evaluations)
    assert agg.score == pytest.approx(78.75)
    # Écart-type d'échantillon de [57.5, 100] : 42.5 / sqrt(2)
    assert agg.std_dev == pytest.approx(30.0520, abs=1e-3)
    assert agg.juror_total == 3
    assert agg.juror_complete == 2
    assert agg.juror_incomplete == 1
    assert any('incomplète' in warning for warning in agg.warnings)


def test_criterion_breakdown_raw_and_normalized():
    evaluations = [
        ev('jA', 'p1', {'c1': 4, 'c2': 5, 'c3': 10}),
        ev('jB', 'p1', {'c1': 5, 'c2': 10, 'c3': 20}),
        ev('jC', 'p1', {'c1': 3, 'c2': 5}),
    ]
    agg = compute_pitch_aggregates('p1', CRITERIA, evaluations)
    by_id = {c.criterion_id: c for c in agg.criteria}
    assert by_id['c1'].raw_average == pytest.approx(4.5)
    assert by_id['c1'].normalized_average == pytest.approx(90.0)
    assert by_id['c2'].normalized_average == pytest.approx(75.0)
    assert by_id['c3'].raw_average == pytest.approx(15.0)
    assert by_id['c3'].evaluator_count == 2


def test_single_juror_has_no_std_dev():
    agg = compute_pitch_aggregates('p1', CRITERIA, [ev('jA', 'p1', {'c1': 4, 'c2': 5, 'c3': 10})])
    assert agg.score == pytest.approx(57.5)
    assert agg.std_dev is None
    assert agg.juror_complete == 1


def test_other_pitch_evaluations_are_ignored():
    evaluations = [
        ev('jA', 'p1', {'c1': 4, 'c2': 5, 'c3': 10}),
        ev('jB', 'p2', {'c1': 0, 'c2': 0, 'c3': 0}),
    ]
    agg = compute_pitch_aggregates('p1', CRITERIA, evaluations)
    assert agg.juror_total == 1
    assert agg.score == pytest.approx(57.5)


def test_pitch_without_evaluations_has_no_score():
    agg = compute_pitch_aggregates('p1', CRITERIA, [])
    assert agg.score is None
    assert agg.juror_total == 0
    assert agg.warnings


# ---------- Classement global ----------

HEAVY = RubricCriterion(id='h', name='Heavy', weight=3, max_score=20)
LIGHT = RubricCriterion(id='l', name='Light', weight=1, max_score=20)
DUO = [HEAVY, LIGHT]


def _duo(pitch_id, title, h, l):
    return PitchInput(
        pitch_id=pitch_id,
        title=title,
        criteria=DUO,
        evaluations=[ev('jA', pitch_id, {'h': h, 'l': l})],
    )


def test_ranking_ties_broken_by_team_name_not_criterion():
    # Les deux pitchs obtiennent 80 ; à score égal, le nom d'équipe (alphabétique) départage,
    # même si l'un a une meilleure note sur le critère le plus pondéré.
    pa = _duo('pa', 'Zeta', 16, 16)   # score 80, heavy 80
    pb = _duo('pb', 'Alpha', 15, 19)  # score 80, heavy 75
    result = compute_global_ranking([pa, pb])
    assert [e.pitch_id for e in result.ranked] == ['pb', 'pa']
    assert [e.rank for e in result.ranked] == [1, 2]
    assert result.ranked[0].aggregate.score == pytest.approx(80.0)


def test_ranking_full_order_and_unranked_last():
    pa = _duo('pa', 'Zeta', 16, 16)
    pb = _duo('pb', 'Alpha', 15, 19)
    pd = _duo('pd', 'Beta', 10, 10)
    pe = _duo('pe', 'Beta', 10, 10)
    pc = PitchInput(pitch_id='pc', title='Sans note', criteria=DUO, evaluations=[])
    result = compute_global_ranking([pc, pe, pd, pb, pa])
    # Score d'abord : pb (Alpha) puis pa (Zeta) à 80 ; pd et pe (Beta) à 50 ; pc non évalué.
    assert [e.pitch_id for e in result.entries] == ['pb', 'pa', 'pd', 'pe', 'pc']
    assert [e.rank for e in result.entries] == [1, 2, 3, 4, None]
    assert [e.pitch_id for e in result.unranked] == ['pc']


def test_ranking_is_independent_of_input_order():
    pitches = [_duo('pa', 'Zeta', 16, 16), _duo('pb', 'Alpha', 15, 19), _duo('pd', 'Beta', 10, 10)]
    forward = compute_global_ranking(pitches)
    backward = compute_global_ranking(list(reversed(pitches)))
    assert forward == backward


def test_team_name_is_case_insensitive():
    # « alpha » (minuscule) doit précéder « Beta » malgré la casse.
    lower = _duo('p1', 'alpha', 10, 10)
    upper = _duo('p2', 'Beta', 10, 10)
    result = compute_global_ranking([upper, lower])
    assert [e.pitch_id for e in result.ranked] == ['p1', 'p2']


def test_pitch_id_breaks_full_ties():
    # Même score, même nom d'équipe (casse différente) : l'identifiant croissant départage.
    first = _duo('p9', 'beta', 10, 10)
    second = _duo('p2', 'Beta', 10, 10)
    result = compute_global_ranking([first, second])
    assert [e.pitch_id for e in result.ranked] == ['p2', 'p9']


def test_incomplete_juror_pitch_is_unranked():
    partial = PitchInput(
        pitch_id='px',
        title='Partiel',
        criteria=DUO,
        evaluations=[ev('jA', 'px', {'h': 20})],
    )
    result = compute_global_ranking([partial, _duo('pa', 'Zeta', 16, 16)])
    assert [e.pitch_id for e in result.ranked] == ['pa']
    assert result.unranked[0].pitch_id == 'px'
    assert result.unranked[0].aggregate.juror_incomplete == 1


def test_duplicate_pitch_ids_raise_value_error():
    with pytest.raises(ValueError):
        compute_global_ranking([_duo('pa', 'A', 1, 1), _duo('pa', 'B', 2, 2)])


def test_empty_ranking():
    assert compute_global_ranking([]).entries == ()


def test_criteria_from_rows_defaults_and_zero_weight():
    rows = [
        {'id': 'r1', 'name': 'Innovation', 'weight': 0, 'max_score': 10},
        {'id': 'r2', 'name': 'Autre', 'weight': None, 'max_score': None},
    ]
    criteria = criteria_from_rows(rows)
    assert criteria[0].weight == 0
    assert criteria[0].max_score == 10
    assert criteria[1].weight == 1.0
    assert criteria[1].max_score == 5.0
