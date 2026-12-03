"""Supabase service layer for PitchMind AI.

Every function takes an explicit client, so each user session keeps its own
authenticated client and Row Level Security applies to that user. Failures are
raised as SupabaseServiceError; check_connection never raises.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from config import settings


class SupabaseServiceError(Exception):
    """Raised when Supabase is not configured or a request fails."""


@dataclass(frozen=True)
class ConnectionStatus:
    configured: bool
    connected: bool
    message: str


def is_configured() -> bool:
    return settings.supabase_configured


def new_client() -> Any:
    """Create a new Supabase client with the anon key (RLS applies)."""
    if not is_configured():
        raise SupabaseServiceError('Supabase non configuré (SUPABASE_URL et SUPABASE_ANON_KEY requis).')
    try:
        from supabase import create_client

        return create_client(settings.supabase_url, settings.supabase_anon_key)
    except Exception as exc:
        raise SupabaseServiceError('Initialisation du client Supabase impossible : {}'.format(exc)) from exc


def check_connection(client: Any | None = None) -> ConnectionStatus:
    """Report whether Supabase is configured and reachable. Never raises."""
    if not is_configured():
        return ConnectionStatus(False, False, 'Supabase non configuré')
    try:
        active = client or new_client()
        active.table('hackathons').select('id').limit(1).execute()
        return ConnectionStatus(True, True, 'Supabase connecté')
    except Exception as exc:
        return ConnectionStatus(True, False, 'Connexion Supabase impossible : {}'.format(exc))


def sign_in(client: Any, email: str, password: str) -> str:
    """Sign in with email and password and return the user id."""
    try:
        response = client.auth.sign_in_with_password({'email': email, 'password': password})
    except Exception as exc:
        raise SupabaseServiceError('Connexion refusée : {}'.format(exc)) from exc
    user = getattr(response, 'user', None)
    if user is None:
        raise SupabaseServiceError('Connexion refusée : identifiants invalides.')
    return user.id


def _run(query: Callable[[], Any], label: str) -> list[dict[str, Any]]:
    try:
        response = query()
    except Exception as exc:
        raise SupabaseServiceError('{} : {}'.format(label, exc)) from exc
    return response.data or []


def fetch_hackathons(client: Any) -> list[dict[str, Any]]:
    return _run(
        lambda: client.table('hackathons').select('id,name,created_at').order('created_at').execute(),
        'Lecture des hackathons',
    )


def fetch_pitches(client: Any, hackathon_id: str) -> list[dict[str, Any]]:
    return _run(
        lambda: client.table('pitches')
        .select('id,team_name,title,transcript,summary')
        .eq('hackathon_id', hackathon_id)
        .is_('deleted_at', 'null')
        .order('created_at')
        .execute(),
        'Lecture des pitchs',
    )


def fetch_rubrics(client: Any, hackathon_id: str) -> list[dict[str, Any]]:
    return _run(
        lambda: client.table('rubrics')
        .select('id,name,weight,max_score')
        .eq('hackathon_id', hackathon_id)
        .order('created_at')
        .execute(),
        'Lecture des critères',
    )


def fetch_juror_evaluation(client: Any, pitch_id: str, juror_id: str) -> dict[str, Any]:
    """Return the juror's own scores (rubric_id -> score) and comment for one pitch."""
    rows = _run(
        lambda: client.table('evaluations')
        .select('rubric_id,score')
        .eq('pitch_id', pitch_id)
        .eq('juror_id', juror_id)
        .execute(),
        'Lecture de vos notes',
    )
    feedback = _run(
        lambda: client.table('feedback')
        .select('comment')
        .eq('pitch_id', pitch_id)
        .eq('juror_id', juror_id)
        .order('created_at', desc=True)
        .limit(1)
        .execute(),
        'Lecture de votre commentaire',
    )
    return {
        'scores': {row['rubric_id']: row['score'] for row in rows},
        'comment': feedback[0]['comment'] if feedback else '',
    }


def save_juror_evaluation(
    client: Any,
    pitch_id: str,
    juror_id: str,
    scores: dict[str, int],
    comment: str,
) -> None:
    """Upsert one score per rubric and replace the juror's comment for the pitch."""
    score_rows = [
        {'pitch_id': pitch_id, 'juror_id': juror_id, 'rubric_id': rubric_id, 'score': int(score)}
        for rubric_id, score in scores.items()
    ]
    _run(
        lambda: client.table('evaluations')
        .upsert(score_rows, on_conflict='pitch_id,juror_id,rubric_id')
        .execute(),
        'Enregistrement des notes',
    )
    _run(
        lambda: client.table('feedback')
        .delete()
        .eq('pitch_id', pitch_id)
        .eq('juror_id', juror_id)
        .execute(),
        'Mise à jour du commentaire',
    )
    if comment.strip():
        feedback_row = {'pitch_id': pitch_id, 'juror_id': juror_id, 'comment': comment.strip()}
        _run(
            lambda: client.table('feedback').insert(feedback_row).execute(),
            'Enregistrement du commentaire',
        )


def fetch_score_summary(client: Any, hackathon_id: str) -> dict[str, dict[str, Any]]:
    """Aggregated scores per pitch for the organizer (no individual notes).

    Requires the pitch_score_summary function from sql/organizer_aggregates.sql.
    """
    rows = _run(
        lambda: client.rpc('pitch_score_summary', {'h_id': hackathon_id}).execute(),
        'Lecture des agrégats',
    )
    return {
        row['pitch_id']: {
            'evaluators': int(row['evaluator_count']),
            'avg_score': float(row['avg_score']) if row['avg_score'] is not None else None,
        }
        for row in rows
    }
