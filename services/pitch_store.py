"""Supabase persistence for pitches and their audio (live mode only).

Audio is stored in the private Supabase Storage bucket AUDIO_BUCKET. The bucket and
its policies must be created in Supabase before audio upload works; if the upload
fails, the caller keeps the pitch without audio.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from services.supabase_client import SupabaseServiceError

AUDIO_BUCKET = 'pitch-audio'


def _safe_name(filename: str) -> str:
    return re.sub(r'[^A-Za-z0-9._-]', '_', filename)


def upload_audio(client: Any, hackathon_id: str, filename: str, audio: bytes) -> str:
    """Upload audio to the private bucket and return the storage path."""
    path = '{}/{}-{}'.format(hackathon_id, uuid.uuid4().hex, _safe_name(filename))
    try:
        client.storage.from_(AUDIO_BUCKET).upload(path, audio)
    except Exception as exc:
        raise SupabaseServiceError('Envoi audio impossible : {}'.format(exc)) from exc
    return path


def create_pitch(
    client: Any,
    hackathon_id: str,
    team_name: str,
    title: str,
    audio_path: str | None,
    transcript: str,
    summary: dict[str, Any],
) -> dict[str, Any]:
    """Insert a pitch row with its transcript and structured summary."""
    row = {
        'hackathon_id': hackathon_id,
        'team_name': team_name,
        'title': title,
        'audio_path': audio_path,
        'transcript': transcript,
        'summary': summary,
    }
    try:
        response = client.table('pitches').insert(row).execute()
    except Exception as exc:
        raise SupabaseServiceError('Enregistrement du pitch impossible : {}'.format(exc)) from exc
    rows = response.data or []
    if not rows:
        raise SupabaseServiceError('Enregistrement du pitch impossible : aucune ligne retournée.')
    return rows[0]
