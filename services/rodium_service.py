"""RodiumAI service for PitchMind AI (Member 3).

Public interface:
- transcribe_audio(audio_bytes, filename, model=None) -> TranscriptResult
- generate_pitch_summary(transcript, model=None) -> SummaryResult
- process_pitch_audio(audio_bytes, filename, stt_model=None, summary_model=None) -> dict
- check_catalogue() -> CatalogueResult

Endpoints (base https://api.rodiumai.io/v1, OpenAI-compatible):
- POST /audio/transcriptions
- POST /chat/completions
- GET  /models

API key: RODIUM_API_KEY, falling back to RODIUMAI_API_KEY.
Models: STT_MODEL (default google/gemini-3.5-transcribe), SUMMARY_MODEL (default openai/gpt-4o-mini).
Supported summary models: openai/gpt-4o-mini, anthropic/claude-haiku-5-5.

Input problems (bad format, empty or oversized file, audio longer than MAX_AUDIO_SECONDS,
empty transcript) raise RodiumServiceError.
API problems (missing key, invalid key, timeout, HTTP error, bad JSON) never crash the app:
they return a simulated result with source 'mock' and a French warning.
"""

from __future__ import annotations

import io
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any

import requests
from mutagen import File as MutagenFile
from pydantic import BaseModel, ValidationError, field_validator

from config import settings

BASE_URL = 'https://api.rodiumai.io/v1'
DEFAULT_STT_MODEL = 'google/gemini-3.5-transcribe'
DEFAULT_SUMMARY_MODEL = 'openai/gpt-4o-mini'
SUPPORTED_SUMMARY_MODELS = ('openai/gpt-4o-mini', 'anthropic/claude-haiku-5-5')
TRANSCRIBE_TIMEOUT_S = 300
SUMMARY_TIMEOUT_S = 120
CATALOGUE_TIMEOUT_S = 30
SOURCE_RODIUMAI = 'rodiumai'
SOURCE_MOCK = 'mock'
NOT_MENTIONED = 'Non mentionné'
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


class RodiumServiceError(Exception):
    """Input problem that must stop processing (not an API outage)."""


class _RodiumAPIError(Exception):
    """Internal: an API call failed; the caller falls back to simulation."""


class PitchSummary(BaseModel):
    """Structured pitch summary expected by app.py."""

    problem: str = NOT_MENTIONED
    solution: str = NOT_MENTIONED
    target_audience: str = NOT_MENTIONED
    business_model: str = NOT_MENTIONED
    strengths: list[str] = []
    weaknesses: list[str] = []
    suggested_questions: list[str] = []

    @field_validator('problem', 'solution', 'target_audience', 'business_model', mode='before')
    @classmethod
    def _text_or_placeholder(cls, value: Any) -> str:
        text = str(value or '').strip()
        return text or NOT_MENTIONED

    @field_validator('strengths', 'weaknesses', 'suggested_questions', mode='before')
    @classmethod
    def _clean_list(cls, value: Any) -> list[str]:
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            value = []
        return [str(item).strip() for item in value if str(item).strip()]


@dataclass(frozen=True)
class TranscriptResult:
    text: str
    source: str
    model: str
    warning: str | None = None


@dataclass(frozen=True)
class SummaryResult:
    data: dict[str, Any]
    source: str
    model: str
    warning: str | None = None


@dataclass(frozen=True)
class CatalogueResult:
    ok: bool
    models: list[str] = field(default_factory=list)
    error: str | None = None


# ---------- Configuration ----------

def api_key() -> str:
    return (os.getenv('RODIUM_API_KEY') or os.getenv('RODIUMAI_API_KEY') or settings.rodiumai_api_key or '').strip()


def api_ready() -> bool:
    return bool(api_key())


def base_url() -> str:
    return (os.getenv('RODIUMAI_BASE_URL') or settings.rodiumai_base_url or BASE_URL).strip().rstrip('/')


def default_stt_model() -> str:
    return (os.getenv('STT_MODEL') or settings.stt_model or DEFAULT_STT_MODEL).strip()


def default_summary_model() -> str:
    return (os.getenv('SUMMARY_MODEL') or settings.summary_model or DEFAULT_SUMMARY_MODEL).strip()


def _headers() -> dict[str, str]:
    return {'Authorization': 'Bearer ' + api_key()}


def _check_response(response: requests.Response, label: str) -> None:
    if response.status_code == 401:
        raise _RodiumAPIError('{} : clé API invalide ou refusée (HTTP 401)'.format(label))
    if response.status_code >= 400:
        raise _RodiumAPIError('{} HTTP {} : {}'.format(label, response.status_code, response.text[:200]))


def _audio_duration_seconds(audio: bytes, filename: str) -> float | None:
    """Durée de l'audio en secondes via mutagen, ou None si le fichier n'est pas lisible."""
    try:
        parsed = MutagenFile(io.BytesIO(audio), filename=filename)
        if parsed is not None and getattr(parsed, 'info', None) is not None:
            return float(parsed.info.length)
    except Exception:
        return None
    return None


def validate_audio(
    filename: str,
    size_bytes: int,
    max_mb: int | None = None,
    audio: bytes | None = None,
    max_seconds: int | None = None,
) -> None:
    """Raise RodiumServiceError if the audio file cannot be processed.

    La durée n'est vérifiée que si le contenu audio est fourni et lisible par mutagen ;
    un fichier illisible ne bloque pas le traitement (la limite de taille reste appliquée).
    """
    if not filename or not filename.lower().endswith(ALLOWED_AUDIO_EXTENSIONS):
        raise RodiumServiceError('Format audio non pris en charge : {}'.format(filename))
    if size_bytes == 0:
        raise RodiumServiceError('Le fichier audio est vide.')
    limit_mb = max_mb if max_mb is not None else settings.max_audio_mb
    if size_bytes > limit_mb * 1024 * 1024:
        raise RodiumServiceError('Fichier trop volumineux : maximum {} Mo.'.format(limit_mb))
    limit_seconds = max_seconds if max_seconds is not None else settings.max_audio_seconds
    if audio is not None and limit_seconds and limit_seconds > 0:
        duration = _audio_duration_seconds(audio, filename)
        if duration is not None and duration > limit_seconds:
            raise RodiumServiceError(
                'Durée audio trop longue ({:.0f} s) : maximum {} s.'.format(duration, limit_seconds)
            )


# ---------- Transcription (STT) ----------

def mock_transcript(filename: str) -> str:
    return (
        '[Transcription simulée pour {}] Ce texte de démonstration remplace la transcription réelle. '
        'Configurez RODIUM_API_KEY et STT_MODEL pour transcrire l’audio.'
    ).format(filename)


def transcribe_audio(audio_bytes: bytes, filename: str, model: str | None = None) -> TranscriptResult:
    """Transcribe audio with RodiumAI; simulate with a warning if the API is unavailable."""
    validate_audio(filename, len(audio_bytes), audio=audio_bytes)
    chosen = (model or default_stt_model()).strip()
    if not api_ready():
        return TranscriptResult(
            mock_transcript(filename), SOURCE_MOCK, chosen,
            'Clé RODIUM_API_KEY absente : transcription simulée.',
        )
    try:
        response = requests.post(
            base_url() + '/audio/transcriptions',
            headers=_headers(),
            files={'file': (filename, audio_bytes)},
            data={'model': chosen},
            timeout=TRANSCRIBE_TIMEOUT_S,
        )
        _check_response(response, 'Transcription')
        text = str(response.json().get('text', '')).strip()
        if not text:
            raise _RodiumAPIError('Transcription : réponse vide')
        return TranscriptResult(text, SOURCE_RODIUMAI, chosen)
    except requests.Timeout:
        reason = 'délai dépassé'
    except requests.RequestException as exc:
        reason = 'erreur réseau : {}'.format(exc)
    except (_RodiumAPIError, ValueError, AttributeError) as exc:
        reason = str(exc)
    return TranscriptResult(
        mock_transcript(filename), SOURCE_MOCK, chosen,
        'RodiumAI indisponible pour la transcription ({}). Transcription simulée utilisée.'.format(reason),
    )


# ---------- Summary (chat completion) ----------

def mock_summary(transcript: str) -> dict[str, Any]:
    first_sentence = re.split(r'(?<=[.!?])\s+', transcript.strip())[0][:300]
    return PitchSummary(
        problem=first_sentence,
        solution='Synthèse simulée : à compléter par le juré après écoute.',
        strengths=['Analyse automatique non disponible (simulation)'],
        weaknesses=['Analyse automatique non disponible (simulation)'],
        suggested_questions=['Question à définir par le juré'],
    ).model_dump()


def parse_summary(content: str) -> dict[str, Any]:
    """Extract the JSON object from model output and validate it with PitchSummary."""
    start = content.find('{')
    end = content.rfind('}')
    if start == -1 or end <= start:
        raise _RodiumAPIError('JSON introuvable dans la réponse du modèle')
    try:
        raw = json.loads(content[start:end + 1])
    except json.JSONDecodeError as exc:
        raise _RodiumAPIError('JSON invalide dans la réponse du modèle : {}'.format(exc)) from exc
    if not isinstance(raw, dict):
        raise _RodiumAPIError('La réponse du modèle n’est pas un objet JSON')
    try:
        return PitchSummary.model_validate(raw).model_dump()
    except ValidationError as exc:
        raise _RodiumAPIError('Schéma de synthèse invalide : {}'.format(exc.errors()[0]['msg'])) from exc


def generate_pitch_summary(transcript: str, model: str | None = None) -> SummaryResult:
    """Produce a structured pitch analysis; simulate with a warning if the API is unavailable."""
    if not transcript or not transcript.strip():
        raise RodiumServiceError('Transcription vide : impossible de produire une synthèse.')
    chosen = (model or default_summary_model()).strip()
    if chosen not in SUPPORTED_SUMMARY_MODELS:
        raise RodiumServiceError(
            'Modèle de synthèse non pris en charge : {}. Choisir parmi : {}.'.format(
                chosen, ', '.join(SUPPORTED_SUMMARY_MODELS))
        )
    if not api_ready():
        return SummaryResult(
            mock_summary(transcript), SOURCE_MOCK, chosen,
            'Clé RODIUM_API_KEY absente : synthèse simulée.',
        )
    payload = {
        'model': chosen,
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
        return SummaryResult(parse_summary(content), SOURCE_RODIUMAI, chosen)
    except requests.Timeout:
        reason = 'délai dépassé'
    except requests.RequestException as exc:
        reason = 'erreur réseau : {}'.format(exc)
    except (_RodiumAPIError, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        reason = str(exc)
    return SummaryResult(
        mock_summary(transcript), SOURCE_MOCK, chosen,
        'RodiumAI indisponible pour la synthèse ({}). Synthèse simulée utilisée.'.format(reason),
    )


# ---------- Combined pipeline ----------

def process_pitch_audio(
    audio_bytes: bytes,
    filename: str,
    stt_model: str | None = None,
    summary_model: str | None = None,
) -> dict[str, Any]:
    """Transcribe then summarize. Returns transcript, summary, sources and warnings."""
    transcript = transcribe_audio(audio_bytes, filename, model=stt_model)
    summary = generate_pitch_summary(transcript.text, model=summary_model)
    warnings = [w for w in (transcript.warning, summary.warning) if w]
    return {
        'transcript': transcript.text,
        'transcript_source': transcript.source,
        'stt_model': transcript.model,
        'summary': summary.data,
        'summary_source': summary.source,
        'summary_model': summary.model,
        'warnings': warnings,
    }


# ---------- Catalogue check ----------

def check_catalogue() -> CatalogueResult:
    """List models available on RodiumAI (GET /models). Never raises."""
    if not api_ready():
        return CatalogueResult(False, error='Clé RODIUM_API_KEY absente.')
    try:
        response = requests.get(base_url() + '/models', headers=_headers(), timeout=CATALOGUE_TIMEOUT_S)
        _check_response(response, 'Catalogue')
        data = response.json().get('data', [])
        models = sorted({str(item.get('id')) for item in data if isinstance(item, dict) and item.get('id')})
        return CatalogueResult(True, models=models)
    except requests.Timeout:
        return CatalogueResult(False, error='Catalogue : délai dépassé.')
    except requests.RequestException as exc:
        return CatalogueResult(False, error='Catalogue : erreur réseau ({}).'.format(exc))
    except (_RodiumAPIError, ValueError, AttributeError) as exc:
        return CatalogueResult(False, error=str(exc))
