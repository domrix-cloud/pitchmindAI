import io
import wave
from dataclasses import replace
from unittest.mock import MagicMock, patch

import pytest
import requests

from services import rodium_client


def _make_wav_bytes(duration_seconds: float = 1.0, sample_rate: int = 8000) -> bytes:
    """Crée un petit fichier audio WAV valide en mémoire pour les tests."""
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b'\x00\x00' * int(sample_rate * duration_seconds))
    return buf.getvalue()


def test_validate_audio_rejects_bad_extension():
    with pytest.raises(rodium_client.RodiumError, match='Format audio'):
        rodium_client.validate_audio('pitch.txt', 100)


def test_validate_audio_rejects_empty_file():
    with pytest.raises(rodium_client.RodiumError, match='vide'):
        rodium_client.validate_audio('pitch.wav', 0)


def test_validate_audio_rejects_oversized_file(monkeypatch):
    monkeypatch.setattr(rodium_client, 'settings', replace(rodium_client.settings, max_audio_mb=1))
    with pytest.raises(rodium_client.RodiumError, match='volumineux'):
        rodium_client.validate_audio('pitch.mp3', 2 * 1024 * 1024)


def test_validate_audio_rejects_too_long_audio(monkeypatch):
    monkeypatch.setattr(rodium_client, 'settings', replace(rodium_client.settings, max_audio_seconds=2))
    long_wav = _make_wav_bytes(duration_seconds=4.0)
    with pytest.raises(rodium_client.RodiumError, match='Durée audio'):
        rodium_client.validate_audio('pitch.wav', len(long_wav), audio=long_wav)


def test_demo_mode_returns_mock_without_api_call():
    wav = _make_wav_bytes(1.0)
    with patch('services.rodium_client.requests.post') as mock_post:
        t_res = rodium_client.transcribe(wav, 'demo.wav', demo_mode=True)
        s_res = rodium_client.summarize('Bonjour, voici notre projet.', demo_mode=True)

    mock_post.assert_not_called()
    assert t_res.source == 'mock'
    assert t_res.warning is not None
    assert s_res.source == 'mock'
    assert set(s_res.data.keys()) == {
        'problem', 'solution', 'target_audience', 'business_model',
        'strengths', 'weaknesses', 'suggested_questions',
    }


def test_api_timeout_falls_back_gracefully(monkeypatch):
    monkeypatch.setattr(
        rodium_client,
        'settings',
        replace(rodium_client.settings, rodiumai_api_key='fake-key', stt_model='google/gemini-3.5-transcribe'),
    )
    wav = _make_wav_bytes(1.0)

    with patch('services.rodium_client.requests.post', side_effect=requests.Timeout('timeout')):
        res = rodium_client.transcribe(wav, 'pitch.wav', demo_mode=False)

    assert res.source == 'mock'
    assert 'indisponible' in res.warning


def test_successful_transcription_and_summary(monkeypatch):
    monkeypatch.setattr(
        rodium_client,
        'settings',
        replace(
            rodium_client.settings,
            rodiumai_api_key='fake-key',
            stt_model='google/gemini-3.5-transcribe',
            summary_model='openai/gpt-4o-mini',
        ),
    )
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

    with patch('services.rodium_client.requests.post', side_effect=[mock_stt_resp, mock_sum_resp]):
        t_res = rodium_client.transcribe(wav, 'pitch.wav', demo_mode=False)
        s_res = rodium_client.summarize(t_res.text, demo_mode=False)

    assert t_res.source == 'rodiumai'
    assert s_res.source == 'rodiumai'
    assert s_res.data['business_model'] == 'Non mentionné'
