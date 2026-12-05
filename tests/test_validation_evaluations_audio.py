import io
import wave
from unittest.mock import MagicMock

import pytest

from services import rodium_service, supabase_client


def _make_wav_bytes(duration_seconds: float = 1.0, sample_rate: int = 8000) -> bytes:
    """Génère un fichier audio WAV valide en mémoire pour les tests."""
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b'\x00\x00' * int(sample_rate * duration_seconds))
    return buf.getvalue()


# ---------- Tests robustesse audio (mutagen) ----------

def test_audio_unreadable_or_corrupted_raises_explicit_error():
    corrupted_bytes = b'cecinesontpasdesdonneesaudio'
    with pytest.raises(rodium_service.RodiumServiceError, match='illisible ou corrompu'):
        rodium_service.validate_audio('pitch_corrompu.mp3', len(corrupted_bytes), audio=corrupted_bytes)


def test_audio_exceeding_max_duration_raises_explicit_error():
    long_wav = _make_wav_bytes(duration_seconds=5.0)
    with pytest.raises(rodium_service.RodiumServiceError, match='Durée audio trop longue'):
        rodium_service.validate_audio(
            'pitch_long.wav',
            len(long_wav),
            audio=long_wav,
            max_seconds=2,
        )


def test_audio_valid_duration_passes():
    valid_wav = _make_wav_bytes(duration_seconds=1.5)
    rodium_service.validate_audio(
        'pitch_ok.wav',
        len(valid_wav),
        audio=valid_wav,
        max_seconds=5,
    )


# ---------- Tests validation des évaluations avant Supabase ----------

SAMPLE_RUBRICS = [
    {'id': 'rub-1', 'name': 'Innovation', 'weight': 1.0, 'max_score': 5},
    {'id': 'rub-2', 'name': 'Faisabilité', 'weight': 1.0, 'max_score': 10},
]


def test_rejects_incomplete_payload_missing_criterion_before_supabase():
    mock_client = MagicMock()
    incomplete_scores = {'rub-1': 4}  # rub-2 manquant

    with pytest.raises(supabase_client.SupabaseServiceError, match='Évaluation incomplète'):
        supabase_client.save_juror_evaluation(
            mock_client,
            pitch_id='pitch-1',
            juror_id='juror-1',
            scores=incomplete_scores,
            comment='Bon pitch',
            rubrics=SAMPLE_RUBRICS,
        )

    mock_client.table.assert_not_called()


def test_rejects_score_below_zero_before_supabase():
    mock_client = MagicMock()
    invalid_scores = {'rub-1': -1, 'rub-2': 7}

    with pytest.raises(supabase_client.SupabaseServiceError, match='Note hors bornes'):
        supabase_client.save_juror_evaluation(
            mock_client,
            pitch_id='pitch-1',
            juror_id='juror-1',
            scores=invalid_scores,
            comment='',
            rubrics=SAMPLE_RUBRICS,
        )

    mock_client.table.assert_not_called()


def test_rejects_score_above_max_score_before_supabase():
    mock_client = MagicMock()
    invalid_scores = {'rub-1': 6, 'rub-2': 8}  # rub-1 max_score = 5

    with pytest.raises(supabase_client.SupabaseServiceError, match='Note hors bornes'):
        supabase_client.save_juror_evaluation(
            mock_client,
            pitch_id='pitch-1',
            juror_id='juror-1',
            scores=invalid_scores,
            comment='',
            rubrics=SAMPLE_RUBRICS,
        )

    mock_client.table.assert_not_called()


def test_rejects_none_score_before_supabase():
    mock_client = MagicMock()
    invalid_scores = {'rub-1': None, 'rub-2': 8}

    with pytest.raises(supabase_client.SupabaseServiceError, match='Évaluation incomplète'):
        supabase_client.save_juror_evaluation(
            mock_client,
            pitch_id='pitch-1',
            juror_id='juror-1',
            scores=invalid_scores,
            comment='',
            rubrics=SAMPLE_RUBRICS,
        )

    mock_client.table.assert_not_called()


def test_valid_evaluation_calls_supabase_upsert():
    mock_client = MagicMock()
    valid_scores = {'rub-1': 5, 'rub-2': 10}  # bornes exactes incluses

    supabase_client.save_juror_evaluation(
        mock_client,
        pitch_id='pitch-1',
        juror_id='juror-1',
        scores=valid_scores,
        comment='Très clair',
        rubrics=SAMPLE_RUBRICS,
    )

    mock_client.table.assert_any_call('evaluations')
    mock_client.table.assert_any_call('feedback')
