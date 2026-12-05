import dataclasses
import io
import wave
from unittest.mock import MagicMock, patch

import pytest
import requests

from services import rodium_service


def _make_wav_bytes(duration_seconds: float = 1.0, sample_rate: int = 8000) -> bytes:
    """Crée un petit fichier audio WAV valide en mémoire pour les tests."""
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b'\x00\x00' * int(sample_rate * duration_seconds))
    return buf.getvalue()


@pytest.fixture
def no_api_key(monkeypatch):
    """Force le mode simulation : aucune clé API visible par le service."""
    monkeypatch.delenv('RODIUM_API_KEY', raising=False)
    monkeypatch.delenv('RODIUMAI_API_KEY', raising=False)
    # Settings est un dataclass gelé : on remplace l'objet settings du module par une copie sans clé.
    monkeypatch.setattr(
        rodium_service, 'settings',
        dataclasses.replace(rodium_service.settings, rodiumai_api_key=''),
    )


@pytest.fixture
def with_api_key(monkeypatch):
    monkeypatch.setenv('RODIUM_API_KEY', 'fake-key')
    monkeypatch.delenv('RODIUMAI_API_KEY', raising=False)


def test_validate_audio_rejects_bad_extension():
    with pytest.raises(rodium_service.RodiumServiceError, match='Format audio'):
        rodium_service.validate_audio('pitch.txt', 100)


def test_validate_audio_rejects_empty_file():
    with pytest.raises(rodium_service.RodiumServiceError, match='vide'):
        rodium_service.validate_audio('pitch.wav', 0)


def test_validate_audio_rejects_oversized_file():
    with pytest.raises(rodium_service.RodiumServiceError, match='volumineux'):
        rodium_service.validate_audio('pitch.mp3', 2 * 1024 * 1024, max_mb=1)


def test_validate_audio_rejects_too_long_audio():
    long_wav = _make_wav_bytes(duration_seconds=4.0)
    with pytest.raises(rodium_service.RodiumServiceError, match='Durée audio'):
        rodium_service.validate_audio('pitch.wav', len(long_wav), audio=long_wav, max_seconds=2)


def test_unreadable_audio_raises_explicit_error():
    # Un fichier non lisible par mutagen doit lever une erreur explicite pour l'utilisateur.
    with pytest.raises(rodium_service.RodiumServiceError, match='illisible ou corrompu'):
        rodium_service.validate_audio('pitch.mp3', 100, audio=b'not really audio', max_seconds=2)



def test_no_key_returns_mock_without_api_call(no_api_key):
    wav = _make_wav_bytes(1.0)
    with patch('services.rodium_service.requests.post') as mock_post:
        t_res = rodium_service.transcribe_audio(wav, 'demo.wav')
        s_res = rodium_service.generate_pitch_summary('Bonjour, voici notre projet.')

    mock_post.assert_not_called()
    assert t_res.source == 'mock'
    assert t_res.warning is not None
    assert s_res.source == 'mock'
    assert set(s_res.data.keys()) == {
        'problem', 'solution', 'target_audience', 'business_model',
        'strengths', 'weaknesses', 'suggested_questions',
    }


def test_api_timeout_falls_back_gracefully(with_api_key):
    wav = _make_wav_bytes(1.0)

    with patch('services.rodium_service.requests.post', side_effect=requests.Timeout('timeout')):
        res = rodium_service.transcribe_audio(wav, 'pitch.wav')

    assert res.source == 'mock'
    assert 'indisponible' in res.warning


def test_successful_transcription_and_summary(with_api_key):
    wav = _make_wav_bytes(1.0)

    mock_stt_resp = MagicMock(status_code=200)
    mock_stt_resp.json.return_value = {'text': 'Notre app aide les agriculteurs à prévoir la météo.'}

    mock_sum_resp = MagicMock(status_code=200)
    mock_sum_resp.json.return_value = {
        'choices': [{
            'message': {
                'content': '{"problem": "Imprévisibilité météo", "solution": "App mobile prédictive", '
                           '"target_audience": "Agriculteurs", "business_model": "", '
                           '"strengths": ["Besoin réel"], "weaknesses": ["Modèle éco flou"], '
                           '"suggested_questions": ["Quel prix par mois ?"]}'
            }
        }]
    }

    with patch('services.rodium_service.requests.post', side_effect=[mock_stt_resp, mock_sum_resp]):
        t_res = rodium_service.transcribe_audio(wav, 'pitch.wav')
        s_res = rodium_service.generate_pitch_summary(t_res.text)

    assert t_res.source == 'rodiumai'
    assert s_res.source == 'rodiumai'
    assert s_res.data['business_model'] == 'Non mentionné'
