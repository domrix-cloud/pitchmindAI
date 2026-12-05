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


def _first(rows: list[dict[str, Any]], label: str) -> dict[str, Any]:
    if not rows:
        raise SupabaseServiceError('{} : aucune ligne retournée.'.format(label))
    return rows[0]


# ---------- Reads ----------

def fetch_hackathons(client: Any) -> list[dict[str, Any]]:
    return _run(
        lambda: client.table('hackathons')
        .select('id,name,event_date,description,created_at')
        .order('created_at')
        .execute(),
        'Lecture des hackathons',
    )


def fetch_pitches(client: Any, hackathon_id: str) -> list[dict[str, Any]]:
    return _run(
        lambda: client.table('pitches')
        .select('id,team_name,title,audio_path,transcript,summary')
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


def fetch_juror_ids(client: Any, hackathon_id: str) -> list[str]:
    rows = _run(
        lambda: client.table('hackathon_jurors')
        .select('juror_id')
        .eq('hackathon_id', hackathon_id)
        .execute(),
        'Lecture des jurés',
    )
    return [str(row['juror_id']) for row in rows]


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


def fetch_score_summary(client: Any, hackathon_id: str) -> dict[str, dict[str, Any]]:
    """Aggregated scores per pitch for the organizer (no individual notes).

    Requires the pitch_score_summary function from sql/organizer_aggregates.sql.
    """
    rows = _run(
        lambda: client.rpc('pitch_score_summary', {'h_id': hackathon_id}).execute(),
        'Lecture des agrégats',
    )
    return {
        str(row['pitch_id']): {
            'evaluators': int(row['evaluator_count']),
            'avg_score': float(row['avg_score']) if row['avg_score'] is not None else None,
        }
        for row in rows
    }


def fetch_criterion_summary(client: Any, hackathon_id: str) -> dict[str, dict[str, float]]:
    """Average score per pitch and per criterion: pitch_id -> rubric_id -> average.

    Requires the pitch_criterion_summary function from sql/organizer_rankings.sql.
    """
    rows = _run(
        lambda: client.rpc('pitch_criterion_summary', {'h_id': hackathon_id}).execute(),
        'Lecture des moyennes par critère',
    )
    result: dict[str, dict[str, float]] = {}
    for row in rows:
        if row.get('avg_score') is None:
            continue
        result.setdefault(str(row['pitch_id']), {})[str(row['rubric_id'])] = float(row['avg_score'])
    return result


def fetch_ranking_validation(client: Any, hackathon_id: str) -> dict[str, Any] | None:
    rows = _run(
        lambda: client.table('ranking_validations')
        .select('hackathon_id,validated_by,validated_at,snapshot')
        .eq('hackathon_id', hackathon_id)
        .limit(1)
        .execute(),
        'Lecture de la validation du classement',
    )
    return rows[0] if rows else None


def signed_audio_url(client: Any, path: str, ttl_seconds: int) -> str:
    """Return a temporary playback URL for a private audio file."""
    from services.pitch_store import AUDIO_BUCKET

    try:
        response = client.storage.from_(AUDIO_BUCKET).create_signed_url(path, ttl_seconds)
    except Exception as exc:
        raise SupabaseServiceError('Lecture audio impossible : {}'.format(exc)) from exc
    url = (response or {}).get('signedURL') or (response or {}).get('signedUrl')
    if not url:
        raise SupabaseServiceError('Lecture audio impossible : URL indisponible.')
    return str(url)


# ---------- Writes: organizer ----------

def create_hackathon(client: Any, owner_id: str, name: str, event_date: str | None, description: str | None) -> dict[str, Any]:
    row = {'name': name, 'owner_id': owner_id, 'event_date': event_date, 'description': description or None}
    rows = _run(lambda: client.table('hackathons').insert(row).execute(), 'Création du hackathon')
    return _first(rows, 'Création du hackathon')


def update_hackathon(client: Any, hackathon_id: str, name: str, event_date: str | None, description: str | None) -> None:
    row = {'name': name, 'event_date': event_date, 'description': description or None}
    _run(
        lambda: client.table('hackathons').update(row).eq('id', hackathon_id).execute(),
        'Mise à jour du hackathon',
    )


def create_rubric(client: Any, hackathon_id: str, name: str, weight: float, max_score: int) -> dict[str, Any]:
    row = {'hackathon_id': hackathon_id, 'name': name, 'weight': weight, 'max_score': max_score}
    rows = _run(lambda: client.table('rubrics').insert(row).execute(), 'Ajout du critère')
    return _first(rows, 'Ajout du critère')


def update_rubric(client: Any, rubric_id: str, name: str, weight: float, max_score: int) -> None:
    row = {'name': name, 'weight': weight, 'max_score': max_score}
    _run(
        lambda: client.table('rubrics').update(row).eq('id', rubric_id).execute(),
        'Mise à jour du critère',
    )


def delete_rubric(client: Any, rubric_id: str) -> None:
    _run(lambda: client.table('rubrics').delete().eq('id', rubric_id).execute(), 'Suppression du critère')


def create_team(client: Any, hackathon_id: str, team_name: str, title: str) -> dict[str, Any]:
    """Register a team before its pitch is processed (no transcript or summary yet)."""
    row = {'hackathon_id': hackathon_id, 'team_name': team_name, 'title': title}
    rows = _run(lambda: client.table('pitches').insert(row).execute(), 'Ajout de l’équipe')
    return _first(rows, 'Ajout de l’équipe')


def update_pitch_media(
    client: Any,
    pitch_id: str,
    audio_path: str | None,
    transcript: str,
    summary: dict[str, Any],
) -> None:
    row = {'audio_path': audio_path, 'transcript': transcript, 'summary': summary}
    _run(lambda: client.table('pitches').update(row).eq('id', pitch_id).execute(), 'Mise à jour du pitch')


def invite_juror(client: Any, hackathon_id: str, juror_id: str) -> None:
    row = {'hackathon_id': hackathon_id, 'juror_id': juror_id}
    try:
        client.table('hackathon_jurors').insert(row).execute()
    except Exception as exc:
        message = str(exc)
        if 'duplicate' in message.lower() or '23505' in message:
            raise SupabaseServiceError('Ce juré est déjà assigné à ce hackathon.') from exc
        raise SupabaseServiceError('Invitation du juré impossible : {}'.format(exc)) from exc


def save_ranking_validation(
    client: Any,
    hackathon_id: str,
    validated_by: str,
    snapshot: list[dict[str, Any]],
) -> dict[str, Any]:
    row = {'hackathon_id': hackathon_id, 'validated_by': validated_by, 'snapshot': snapshot}
    rows = _run(
        lambda: client.table('ranking_validations').upsert(row, on_conflict='hackathon_id').execute(),
        'Validation du classement',
    )
    return _first(rows, 'Validation du classement')


# ---------- Writes: juror ----------

def validate_evaluation_payload(
    scores: dict[Any, Any],
    rubrics: list[dict[str, Any]] | None = None,
) -> dict[str, int]:
    """Validate that every rubric has an integer score within [0, max_score]."""
    if not scores:
        raise SupabaseServiceError('Évaluation invalide : aucune note fournie.')

    normalized: dict[str, int] = {}
    if rubrics is not None:
        if not rubrics:
            raise SupabaseServiceError('Évaluation invalide : aucun critère configuré.')
        expected_ids = {str(r['id']): r for r in rubrics}
        provided_ids = {str(k) for k in scores.keys()}
        missing = [r.get('name') or str(rid) for rid, r in expected_ids.items() if str(rid) not in provided_ids]
        if missing:
            raise SupabaseServiceError(
                'Évaluation incomplète : note manquante pour {}.'.format(', '.join(missing))
            )
        extra = provided_ids - set(expected_ids.keys())
        if extra:
            raise SupabaseServiceError('Évaluation invalide : critère inconnu dans les notes.')

        for rid, rubric in expected_ids.items():
            raw_val = next(v for k, v in scores.items() if str(k) == rid)
            if raw_val is None or isinstance(raw_val, bool):
                raise SupabaseServiceError(
                    'Évaluation incomplète : note manquante pour « {} ».'.format(rubric.get('name', rid))
                )
            try:
                val = int(raw_val)
            except (TypeError, ValueError) as exc:
                raise SupabaseServiceError(
                    'Note invalide pour « {} » : doit être un entier.'.format(rubric.get('name', rid))
                ) from exc
            if float(raw_val) != val:
                raise SupabaseServiceError(
                    'Note invalide pour « {} » : doit être un entier.'.format(rubric.get('name', rid))
                )
            max_score = int(rubric.get('max_score') or 5)
            if val < 0 or val > max_score:
                raise SupabaseServiceError(
                    'Note hors bornes pour « {} » : {} (attendu entre 0 et {}).'.format(
                        rubric.get('name', rid), val, max_score
                    )
                )
            normalized[rid] = val
    else:
        for rubric_id, raw_val in scores.items():
            if raw_val is None or isinstance(raw_val, bool):
                raise SupabaseServiceError('Évaluation incomplète : note manquante.')
            try:
                val = int(raw_val)
            except (TypeError, ValueError) as exc:
                raise SupabaseServiceError('Note invalide : doit être un entier.') from exc
            if val < 0:
                raise SupabaseServiceError('Note hors bornes : {} (minimum 0).'.format(val))
            normalized[str(rubric_id)] = val

    return normalized


def save_juror_evaluation(
    client: Any,
    pitch_id: str,
    juror_id: str,
    scores: dict[str, int],
    comment: str,
    rubrics: list[dict[str, Any]] | None = None,
) -> None:
    """Validate and upsert one score per rubric, then replace the juror's comment."""
    clean_scores = validate_evaluation_payload(scores, rubrics=rubrics)
    score_rows = [
        {'pitch_id': pitch_id, 'juror_id': juror_id, 'rubric_id': rubric_id, 'score': score}
        for rubric_id, score in clean_scores.items()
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


def get_user_profile(client: Any, user_id: str) -> dict[str, Any] | None:
    """Récupère le profil et le rôle strict d'un utilisateur."""
    try:
        response = (
            client.table('profiles')
            .select('id,role,full_name')
            .eq('id', user_id)
            .single()
            .execute()
        )
        return response.data
    except Exception as exc:
        raise SupabaseServiceError('Lecture du profil impossible : {}'.format(exc)) from exc
