"""RodiumAI client for PitchMind AI: audio transcription and pitch summarization.

Endpoints used (OpenAI-compatible API, base URL https://api.rodiumai.io/v1):
- POST /audio/transcriptions : multipart form with fields file and model, returns {"text": ...}
- POST /chat/completions     : JSON with model and messages, returns choices[0].message.content

Every public function returns a result that records its source ('rodiumai' or 'mock')
and an optional warning, so the UI can tell the user when the simulation was used.
Input problems (format, size, empty text) raise RodiumError and stop processing.
API outages, timeouts, missing keys, or missing models fall back to a simulation.
"""

from __future__ import annotations

import json
import io
import re
from dataclasses import dataclass
from typing import Any

import requests
from mutagen import File as MutagenFile
from config import settings

DEFAULT_BASE_URL = 'https://api.rodiumai.io/v1'
TRANSCRIBE_TIMEOUT_S = 300
SUMMARY_TIMEOUT_S = 120
SOURCE_RODIUMAI = 'rodiumai'
SOURCE_MOCK = 'mock'
NOT_MENTIONED = 'Non mentionné'
SUMMARY_TEXT_KEYS = ('problem', 'solution', 'target_audience', 'business_model')
SUMMARY_LIST_KEYS = ('strengths', 'weaknesses', 'suggested_questions')
ALLOWED_AUDIO_EXTENSIONS = ('.mp3', '.wav', '.m4a', '.ogg', '.webm', '.mp4', '.mpeg', '.mpga', '.flac')

SUMMARY_SYSTEM_PROMPT = (
    'Tu es un assistant qui aide des jurés de hackathon à analyser un pitch. '
    'À partir de la transcription fournie, produis une analyse structurée au format JSON strict, '
    'sans aucun texte autour, avec exactement ces clés : '
    '"problem" (problème adressé, 1 à 2 phrases), '
    '"solution" (solution proposée, 1 à 2 phrases), '
    '"target_audience" (public cible), '
    '"business_model" (modèle économique), '
    '"strengths" (liste de 2 à 4 points forts), '
    '"weaknesses" (liste de 2 à 4 points faibles ou zones d’ombre), '
    '"suggested_questions" (liste de 2 à 4 questions à poser à l’équipe). '
    'Règles : base-toi uniquement sur la transcription, n’invente aucun chiffre ni aucun fait, '
    'et écris "Non mentionné" lorsqu’une information manque. Réponds en français.'
)


class RodiumError(Exception):
    """Input problem that should stop processing (not an API outage)."""


class RodiumAPIError(Exception):
    """Internal: an API call failed and the caller should fall back."""


@dataclass(frozen=True)
class TranscriptResult:
    text: str
    source: str
    warning: str | None = None


@dataclass(frozen=True)
class SummaryResult:
    data: dict[str, Any]
    source: str
    warning: str | None = None


def base_url() -> str:
    return (settings.rodiumai_base_url or DEFAULT_BASE_URL).rstrip('/')


def api_ready() -> bool:
    return bool(settings.rodiumai_api_key)


def _audio_duration_seconds(audio: bytes, filename: str) -> float | None:
    """Return audio duration in seconds if readable, else None."""
    try:
        parsed = MutagenFile(io.BytesIO(audio), filename=filename)
        if parsed is not None and getattr(parsed, 'info', None) is not None:
            return float(parsed.info.length)
    except Exception:
        return None
    return None


def validate_audio(filename: str, size_bytes: int, audio: bytes | None = None) -> None:
    """Raise RodiumError if the file cannot be processed."""
    if not filename.lower().endswith(ALLOWED_AUDIO_EXTENSIONS):
        raise RodiumError('Format audio non pris en charge : {}'.format(filename))
    if size_bytes == 0:
        raise RodiumError('Le fichier audio est vide.')
    max_bytes = settings.max_audio_mb * 1024 * 1024
    if size_bytes > max_bytes:
        raise RodiumError('Fichier trop volumineux : maximum {} Mo.'.format(settings.max_audio_mb))
    max_seconds = getattr(settings, 'max_audio_seconds', 0)
    if audio is not None and max_seconds and max_seconds > 0:
        duration = _audio_duration_seconds(audio, filename)
        if duration is not None and duration > max_seconds:
            raise RodiumError(
                'Durée audio trop longue ({:.0f} s) : maximum {} s.'.format(duration, max_seconds)
            )



def _fallback_reason(demo_mode: bool, model: str, label: str) -> str | None:
    """Return why the simulation must be used before calling the API, or None."""
    if demo_mode:
        return 'Mode démo actif : {} simulée.'.format(label)
    if not api_ready():
        return 'Clé RODIUMAI_API_KEY absente : {} simulée.'.format(label)
    if not model:
        return 'Modèle non configuré pour la {} : {} simulée.'.format(label, label)
    return None


def _headers() -> dict[str, str]:
    return {'Authorization': 'Bearer ' + settings.rodiumai_api_key}


def _check_response(response: requests.Response, label: str) -> None:
    if response.status_code >= 400:
        detail = response.text[:200]
        raise RodiumAPIError('{} HTTP {} : {}'.format(label, response.status_code, detail))


# ---------- Transcription ----------

def mock_transcript(filename: str) -> str:
    return (
        '[Transcription simulée pour {}] Ce texte de démonstration remplace la transcription réelle. '
        'Configurez RODIUMAI_API_KEY et STT_MODEL pour transcrire l’audio.'
    ).format(filename)


def transcribe(audio: bytes, filename: str, demo_mode: bool) -> TranscriptResult:
    """Transcribe an audio file with RodiumAI, or simulate when unavailable."""
    validate_audio(filename, len(audio), audio=audio)
    reason = _fallback_reason(demo_mode, settings.stt_model, 'transcription')
    if reason:
        return TranscriptResult(mock_transcript(filename), SOURCE_MOCK, reason)
    try:
        response = requests.post(
            base_url() + '/audio/transcriptions',
            headers=_headers(),
            files={'file': (filename, audio)},
            data={'model': settings.stt_model},
            timeout=TRANSCRIBE_TIMEOUT_S,
        )
        _check_response(response, 'Transcription')
        text = str(response.json().get('text', '')).strip()
        if not text:
            raise RodiumAPIError('Transcription : réponse vide')
        return TranscriptResult(text, SOURCE_RODIUMAI)
    except (requests.RequestException, RodiumAPIError, ValueError, AttributeError) as exc:
        return TranscriptResult(
            mock_transcript(filename),
            SOURCE_MOCK,
            'RodiumAI indisponible pour la transcription ({}). Transcription simulée utilisée.'.format(exc),
        )


# ---------- Summarization ----------

def parse_summary(content: str) -> dict[str, Any]:
    """Extract the JSON object from the model output and normalize it."""
    start = content.find('{')
    end = content.rfind('}')
    if start == -1 or end <= start:
        raise ValueError('JSON introuvable dans la réponse du modèle')
    raw = json.loads(content[start:end + 1])
    if not isinstance(raw, dict):
        raise ValueError('La réponse du modèle n’est pas un objet JSON')
    return normalize_summary(raw)


def normalize_summary(raw: dict[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for key in SUMMARY_TEXT_KEYS:
        value = str(raw.get(key) or '').strip()
        summary[key] = value or NOT_MENTIONED
    for key in SUMMARY_LIST_KEYS:
        value = raw.get(key)
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            value = []
        summary[key] = [str(item).strip() for item in value if str(item).strip()]
    return summary


def mock_summary(transcript: str) -> dict[str, Any]:
    """Simulated summary: the first sentence of the transcript plus clear placeholders."""
    first_sentence = re.split(r'(?<=[.!?])\s+', transcript.strip())[0][:300]
    return {
        'problem': first_sentence or NOT_MENTIONED,
        'solution': 'Synthèse simulée : à compléter par le juré après écoute.',
        'target_audience': NOT_MENTIONED,
        'business_model': NOT_MENTIONED,
        'strengths': ['Analyse automatique non disponible (simulation)'],
        'weaknesses': ['Analyse automatique non disponible (simulation)'],
        'suggested_questions': ['Question à définir par le juré'],
    }


def summarize(transcript: str, demo_mode: bool) -> SummaryResult:
    """Produce a structured pitch analysis with RodiumAI, or simulate when unavailable."""
    if not transcript.strip():
        raise RodiumError('Transcription vide : impossible de produire une synthèse.')
    reason = _fallback_reason(demo_mode, settings.summary_model, 'synthèse')
    if reason:
        return SummaryResult(mock_summary(transcript), SOURCE_MOCK, reason)
    payload = {
        'model': settings.summary_model,
        'temperature': 0.2,
        'response_format': {'type': 'json_object'},
        'messages': [
            {'role': 'system', 'content': SUMMARY_SYSTEM_PROMPT},
            {'role': 'user', 'content': 'Transcription du pitch :\n\n' + transcript},
        ],
    }
    try:
        response = requests.post(
            base_url() + '/chat/completions',
            headers=_headers(),
            json=payload,
            timeout=SUMMARY_TIMEOUT_S,
        )
        _check_response(response, 'Synthèse')
        content = response.json()['choices'][0]['message']['content']
        return SummaryResult(parse_summary(content), SOURCE_RODIUMAI)
    except (requests.RequestException, RodiumAPIError, ValueError, KeyError, IndexError, TypeError) as exc:
        return SummaryResult(
            mock_summary(transcript),
            SOURCE_MOCK,
            'RodiumAI indisponible pour la synthèse ({}). Synthèse simulée utilisée.'.format(exc),
        )
