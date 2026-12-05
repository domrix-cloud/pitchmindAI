# PitchMind AI - Streamlit entry point.
# Run with: streamlit run app.py
from __future__ import annotations

import json
import uuid
from datetime import date, datetime
from typing import Any

import pandas as pd
import streamlit as st

from config import DEMO_DATA_PATH, SUPPORTED_SUMMARY_MODELS, settings
from services import pitch_store
from services import rodium_service as rodium
from services import supabase_client as db
from services.ranking_adapter import build_organizer_ranking, format_ranking_for_display
from services.supabase_client import SupabaseServiceError

APP_TITLE = 'PitchMind AI'
APP_SUBTITLE = 'Aide à l’évaluation équitable des pitchs de hackathon'
ROLE_ORGANIZER = 'Organisateur'
ROLE_JUROR = 'Juré'
DEMO_JUROR_ID = 'juror-demo-1'
SCORE_MIN = 0
SCORE_MAX = 5
DEFAULT_SCORE = 3
SIGNED_URL_TTL_S = 3600
AUDIO_TYPES = [ext.lstrip('.') for ext in rodium.ALLOWED_AUDIO_EXTENSIONS]
RECOMMENDED_CRITERIA = ('Innovation', 'Faisabilité', 'Business Model', 'Présentation')
SUMMARY_TEXT_FIELDS = [
    ('problem', 'Problème'),
    ('solution', 'Solution'),
    ('target_audience', 'Public cible'),
    ('business_model', 'Modèle économique'),
]
SUMMARY_LIST_FIELDS = [
    ('strengths', 'Points forts'),
    ('weaknesses', 'Points faibles'),
    ('suggested_questions', 'Questions suggérées aux jurés'),
]

st.set_page_config(page_title=APP_TITLE, page_icon='🎯', layout='wide')


# ---------- Helpers ----------

def rubric_max(rubric: dict[str, Any]) -> int:
    return int(rubric.get('max_score') or SCORE_MAX)


def rubric_weight(rubric: dict[str, Any]) -> float:
    return float(rubric.get('weight') or 1)


def parse_date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def format_timestamp(value: Any) -> str:
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')).strftime('%d/%m/%Y %H:%M')
    except ValueError:
        return str(value)


def flash(message: str, kind: str = 'success') -> None:
    """Store a message that is shown after the next rerun."""
    st.session_state['flash'] = (kind, message)


def show_flash() -> None:
    item = st.session_state.pop('flash', None)
    if not item:
        return
    kind, message = item
    if kind == 'error':
        st.error(message)
    else:
        st.success(message)


# ---------- Data access: demo JSON or live Supabase ----------

@st.cache_data
def load_demo_data() -> dict[str, Any]:
    with open(DEMO_DATA_PATH, encoding='utf-8') as fh:
        return json.load(fh)


def init_state() -> None:
    st.session_state.setdefault('role', ROLE_ORGANIZER)
    st.session_state.setdefault('demo_mode', settings.effective_demo_mode)
    st.session_state.setdefault('saved_scores', {})
    st.session_state.setdefault('client', None)
    st.session_state.setdefault('user_id', None)
    st.session_state.setdefault('user_profile', None)
    st.session_state.setdefault('last_error', None)
    st.session_state.setdefault('demo_pitches', [])
    st.session_state.setdefault('demo_rubrics', [])
    st.session_state.setdefault('demo_rubric_edits', {})
    st.session_state.setdefault('demo_removed_rubric_ids', [])
    st.session_state.setdefault('demo_hackathon', None)
    st.session_state.setdefault('demo_validation', None)
    st.session_state.setdefault('last_processed', None)


def live_configured() -> bool:
    return settings.supabase_configured


def active_demo_mode() -> bool:
    # Demo mode is forced on whenever Supabase is not configured.
    return bool(st.session_state.get('demo_mode')) or not live_configured()


def get_client() -> Any:
    if st.session_state['client'] is None:
        st.session_state['client'] = db.new_client()
    return st.session_state['client']


def current_user_id() -> str | None:
    return st.session_state.get('user_id')


def current_juror_id() -> str | None:
    if active_demo_mode():
        return DEMO_JUROR_ID
    return current_user_id()


def demo_aggregates(
    evaluations: list[dict[str, Any]],
    saved_scores: dict[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, float]], dict[str, int]]:
    """Per-criterion averages and evaluator counts computed from demo evaluations."""
    entries: dict[tuple[str, str], dict[Any, Any]] = {}
    for evaluation in evaluations:
        entries[(str(evaluation['juror_id']), str(evaluation['pitch_id']))] = evaluation.get('scores', {})
    for pitch_id, saved in saved_scores.items():
        entries[(DEMO_JUROR_ID, str(pitch_id))] = saved.get('scores', {})
    sums: dict[str, dict[str, list[float]]] = {}
    jurors: dict[str, set[str]] = {}
    for (juror_id, pitch_id), scores in entries.items():
        jurors.setdefault(pitch_id, set()).add(juror_id)
        for rubric_id, score in scores.items():
            sums.setdefault(pitch_id, {}).setdefault(str(rubric_id), []).append(float(score))
    averages = {
        pitch_id: {rubric_id: sum(values) / len(values) for rubric_id, values in per_rubric.items() if values}
        for pitch_id, per_rubric in sums.items()
    }
    return averages, {pitch_id: len(ids) for pitch_id, ids in jurors.items()}


def load_live_data() -> dict[str, Any]:
    client = get_client()
    hackathons = db.fetch_hackathons(client)
    if not hackathons:
        return {
            'hackathon': None, 'hackathon_id': None, 'pitches': [], 'rubrics': [], 'evaluations': [],
            'scores': {}, 'criterion_avgs': {}, 'evaluator_counts': {}, 'juror_ids': [], 'validation': None,
        }
    hackathon = hackathons[0]
    hackathon_id = hackathon['id']
    pitches = [
        {
            'id': p['id'],
            'team': p.get('team_name', ''),
            'title': p.get('title', ''),
            'audio_path': p.get('audio_path'),
            'transcript': p.get('transcript') or '',
            'summary': p.get('summary') or {},
        }
        for p in db.fetch_pitches(client, hackathon_id)
    ]
    scores = db.fetch_score_summary(client, hackathon_id)
    return {
        'hackathon': hackathon,
        'hackathon_id': hackathon_id,
        'pitches': pitches,
        'rubrics': db.fetch_rubrics(client, hackathon_id),
        'evaluations': [],
        'scores': scores,
        'criterion_avgs': db.fetch_criterion_summary(client, hackathon_id),
        'evaluator_counts': {pid: agg['evaluators'] for pid, agg in scores.items()},
        'juror_ids': db.fetch_juror_ids(client, hackathon_id),
        'validation': db.fetch_ranking_validation(client, hackathon_id),
    }


def demo_payload() -> dict[str, Any]:
    data = load_demo_data()
    removed = {str(rid) for rid in st.session_state['demo_removed_rubric_ids']}
    edits = st.session_state['demo_rubric_edits']
    base = [{**r, **edits.get(str(r['id']), {})} for r in data['rubrics']]
    rubrics = [r for r in base + st.session_state['demo_rubrics'] if str(r['id']) not in removed]
    hackathon = {**data['hackathon'], **(st.session_state['demo_hackathon'] or {})}
    criterion_avgs, evaluator_counts = demo_aggregates(data['evaluations'], st.session_state['saved_scores'])
    return {
        'hackathon': hackathon,
        'hackathon_id': hackathon.get('id'),
        'pitches': data['pitches'] + st.session_state['demo_pitches'],
        'rubrics': rubrics,
        'evaluations': data['evaluations'],
        'scores': {},
        'criterion_avgs': criterion_avgs,
        'evaluator_counts': evaluator_counts,
        'juror_ids': [DEMO_JUROR_ID],
        'validation': st.session_state['demo_validation'],
    }


def load_data() -> dict[str, Any]:
    """Return live data when connected, otherwise demo data. Errors fall back to demo."""
    if active_demo_mode():
        return demo_payload()
    try:
        return load_live_data()
    except SupabaseServiceError as exc:
        st.session_state['last_error'] = str(exc)
        return demo_payload()


# ---------- Layout ----------

def render_status() -> None:
    col_demo, col_supabase, col_rodium = st.columns(3)
    with col_demo:
        if active_demo_mode():
            st.info('Mode démo actif')
        else:
            st.success('Mode démo désactivé')
    with col_supabase:
        if not live_configured():
            st.warning('Supabase non configuré')
        elif active_demo_mode():
            st.warning('Supabase configuré (non utilisé en mode démo)')
        else:
            status = db.check_connection(st.session_state.get('client'))
            if status.connected:
                st.success('Supabase connecté')
            else:
                st.error(status.message)
    with col_rodium:
        if not rodium.api_ready():
            st.warning('RodiumAI non configuré : transcription et synthèse simulées (clé RODIUM_API_KEY absente)')
        elif active_demo_mode():
            st.info('RodiumAI configuré (non utilisé en mode démo)')
        else:
            st.success('RodiumAI configuré')
    if st.session_state.get('last_error'):
        st.error('Lecture Supabase impossible, données démo affichées : ' + st.session_state['last_error'])


def render_header() -> None:
    st.title(APP_TITLE)
    st.caption(APP_SUBTITLE)
    render_status()
    st.divider()


def render_sidebar() -> str:
    with st.sidebar:
        st.header('Navigation')
        is_auth = bool(st.session_state.get('user_id'))
        is_demo = bool(st.session_state.get('demo_mode', False))
        if is_auth and not is_demo:
            current_role = st.session_state.get('role', 'juror')
            label = 'Organisateur' if current_role == 'organizer' else 'Juré'
            st.info(f'Rôle vérifié : {label}')
            role = ROLE_ORGANIZER if current_role == 'organizer' else ROLE_JUROR
        else:
            role = st.radio(
                'Rôle (simulation)',
                [ROLE_ORGANIZER, ROLE_JUROR],
                index=0 if st.session_state.get('role') == 'organizer' else 1,
                key='role_selector',
            )
            st.session_state['role'] = 'organizer' if role == ROLE_ORGANIZER else 'juror'
        if not is_auth:
            st.toggle(
                'Mode démo',
                key='demo_mode',
                help='Utilise les données locales et n’appelle pas Supabase ni RodiumAI.',
            )
        if is_auth:
            if st.button('Se déconnecter', key='btn_logout'):
                st.session_state['user_id'] = None
                st.session_state['role'] = 'juror'
                st.session_state['user_profile'] = None
                st.session_state['client'] = None
                st.session_state['saved_scores'] = {}
                st.rerun()
        elif not active_demo_mode():
            render_login()
    return role


def render_login() -> None:
    st.subheader('Connexion')
    if current_user_id():
        st.success('Connecté. Vos données correspondent à votre compte.')
        if st.button('Se déconnecter'):
            st.session_state['user_id'] = None
            st.session_state['role'] = 'juror'
            st.session_state['user_profile'] = None
            st.session_state['client'] = None
            st.session_state['saved_scores'] = {}
            flash('Vous êtes déconnecté.')
            st.rerun()
        return
    st.caption('Connectez-vous avec le compte attribué par l’organisateur.')
    with st.form('login-form'):
        email = st.text_input('Courriel')
        password = st.text_input('Mot de passe', type='password')
        submitted = st.form_submit_button('Se connecter')
    if submitted:
        if not email.strip() or not password:
            st.error('Saisissez votre courriel et votre mot de passe.')
            return
        try:
            client = get_client()
            user_id = db.sign_in(client, email.strip(), password)
            if user_id:
                st.session_state['user_id'] = user_id
                try:
                    profile = db.get_user_profile(client, user_id)
                    st.session_state['user_profile'] = profile
                    user_role = profile.get('role', 'juror') if profile else 'juror'
                except Exception:
                    user_role = 'juror'
                st.session_state['role'] = user_role
                st.success('Connexion réussie')
                st.rerun()
        except SupabaseServiceError as exc:
            st.error(str(exc))


def render_summary(summary: dict[str, Any]) -> None:
    if not summary:
        st.info('Synthèse non disponible pour ce pitch.')
        return
    for key, label in SUMMARY_TEXT_FIELDS:
        st.markdown('**{}** : {}'.format(label, summary.get(key) or '-'))
    for key, label in SUMMARY_LIST_FIELDS:
        st.markdown('**{}**'.format(label))
        items = summary.get(key) or []
        if not items:
            st.write('-')
        for item in items:
            st.markdown('- ' + str(item))


# ---------- Organizer: ranking ----------

def compute_ranking(
    pitches: list[dict[str, Any]],
    rubrics: list[dict[str, Any]],
    criterion_avgs: dict[str, dict[str, float]],
) -> list[dict[str, Any]]:
    """Deterministic ranking: weighted share of each criterion's maximum, out of 100.

    Pitches without any evaluation are listed last without a rank. Ties are broken by
    team name then pitch id, so the same data always gives the same order.
    """
    rows: list[dict[str, Any]] = []
    for pitch in pitches:
        pid = str(pitch['id'])
        averages = criterion_avgs.get(pid, {})
        weighted_sum = 0.0
        weight_sum = 0.0
        per_criterion: dict[str, float] = {}
        for rubric in rubrics:
            rid = str(rubric['id'])
            if rid not in averages:
                continue
            average = float(averages[rid])
            weight = rubric_weight(rubric)
            per_criterion[rubric['name']] = average
            weighted_sum += (average / rubric_max(rubric)) * weight
            weight_sum += weight
        score = round(weighted_sum / weight_sum * 100, 2) if weight_sum > 0 else None
        rows.append({
            'pitch_id': pid,
            'team': pitch['team'],
            'title': pitch['title'],
            'scores': per_criterion,
            'score': score,
        })
    rated = sorted(
        (r for r in rows if r['score'] is not None),
        key=lambda r: (-r['score'], r['team'].lower(), r['pitch_id']),
    )
    unrated = sorted(
        (r for r in rows if r['score'] is None),
        key=lambda r: (r['team'].lower(), r['pitch_id']),
    )
    for index, row in enumerate(rated, start=1):
        row['rank'] = index
    for row in unrated:
        row['rank'] = None
    return rated + unrated


def ranking_snapshot(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {'pitch_id': r['pitch_id'], 'rank': r['rank'], 'score': r['final_score']}
        for r in rows if r['rank'] is not None
    ]


def render_rankings(data: dict[str, Any]) -> None:
    st.subheader('Classement provisoire')
    if not data.get('pitches') or not any(data.get('evaluator_counts', {}).values()):
        st.info('Aucune évaluation soumise pour le moment')
        return
    rubrics = data['rubrics']
    if not rubrics:
        st.info('Configurez au moins un critère pour calculer le classement.')
        return

    if active_demo_mode():
        demo_rows = compute_ranking(data['pitches'], rubrics, data['criterion_avgs'])
        rows = [
            {
                'rank': row['rank'],
                'pitch_id': row['pitch_id'],
                'team_name': row['team'],
                'title': row['title'],
                'final_score': row['score'],
                'evaluators': data['evaluator_counts'].get(row['pitch_id'], 0),
                'criteria': [
                    {
                        'name': rubric['name'],
                        'average': row['scores'].get(rubric['name']),
                    }
                    for rubric in rubrics
                ],
            }
            for row in demo_rows
        ]
        ranking = {'rows': rows}
    else:
        try:
            ranking = build_organizer_ranking(get_client(), data['hackathon_id'])
        except SupabaseServiceError as exc:
            st.error('Calcul du classement impossible : ' + str(exc))
            return
        rows = ranking['rows']

    if not rows or not any(row['evaluators'] > 0 for row in rows):
        st.info('Aucune évaluation soumise pour le moment')
        return

    st.dataframe(
        pd.DataFrame(format_ranking_for_display(ranking)),
        use_container_width=True,
        hide_index=True,
    )
    st.caption(
        'Score global : moyenne pondérée des notes moyennes par critère, ramenée sur 100. '
        'Les égalités sont départagées par ordre alphabétique du nom d’équipe.'
    )

    st.markdown('**Statut de la validation**')
    validation = data.get('validation')
    snapshot = ranking_snapshot(rows)
    if validation:
        st.success('Classement validé le {}.'.format(format_timestamp(validation.get('validated_at', ''))))
        if validation.get('snapshot') != snapshot:
            st.warning('Le classement a changé depuis la dernière validation. Validez-le à nouveau.')
    else:
        st.info('Classement non encore validé.')

    if st.button('Valider le classement final', type='primary', disabled=not snapshot):
        validate_ranking(data, snapshot)


def validate_ranking(data: dict[str, Any], snapshot: list[dict[str, Any]]) -> None:
    if active_demo_mode():
        st.session_state['demo_validation'] = {
            'validated_at': datetime.now().isoformat(timespec='seconds'),
            'snapshot': snapshot,
        }
        flash('Classement validé (mode démo, conservé pour cette session).')
        st.rerun()
    try:
        db.save_ranking_validation(get_client(), data['hackathon_id'], current_user_id(), snapshot)
    except SupabaseServiceError as exc:
        st.error('Validation impossible : ' + str(exc))
        return
    flash('Classement final validé et enregistré.')
    st.rerun()


# ---------- Organizer: dashboard and configuration ----------

def render_dashboard(data: dict[str, Any]) -> None:
    pitches = data['pitches']
    evaluator_counts = data['evaluator_counts']
    evaluated = sum(1 for p in pitches if evaluator_counts.get(str(p['id']), 0) > 0)
    col_pitches, col_evaluated, col_criteria, col_jurors = st.columns(4)
    col_pitches.metric('Équipes / pitchs', len(pitches))
    col_evaluated.metric('Pitchs évalués', evaluated)
    col_criteria.metric('Critères', len(data['rubrics']))
    col_jurors.metric('Jurés invités', len(data['juror_ids']))

    rows = []
    for pitch in pitches:
        count = evaluator_counts.get(str(pitch['id']), 0)
        rows.append({
            'Équipe': pitch['team'],
            'Titre': pitch['title'],
            'Transcription': 'Disponible' if pitch.get('transcript') else 'En attente',
            'Synthèse': 'Disponible' if pitch.get('summary') else 'En attente',
            'Jurés ayant évalué': count,
            'Statut': 'Évalué' if count else 'Non évalué',
        })
    if rows:
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    st.caption('Seuls les agrégats sont affichés. Les notes individuelles des jurés ne sont pas visibles pour l’organisateur.')


def save_hackathon(data: dict[str, Any], name: str, event_date: str, description: str) -> None:
    if active_demo_mode():
        st.session_state['demo_hackathon'] = {'name': name, 'event_date': event_date, 'description': description}
        flash('Hackathon enregistré (mode démo, conservé pour cette session).')
        st.rerun()
    try:
        if data.get('hackathon_id'):
            db.update_hackathon(get_client(), data['hackathon_id'], name, event_date, description)
            message = 'Hackathon mis à jour.'
        else:
            db.create_hackathon(get_client(), current_user_id(), name, event_date, description)
            message = 'Hackathon créé.'
    except SupabaseServiceError as exc:
        st.error(str(exc))
        return
    flash(message)
    st.rerun()


def render_hackathon_form(data: dict[str, Any]) -> None:
    st.subheader('Hackathon')
    hackathon = data.get('hackathon') or {}
    exists = bool(data.get('hackathon_id'))
    if not exists:
        st.info('Aucun hackathon n’existe encore. Créez-en un pour commencer.')
    with st.form('hackathon-form'):
        name = st.text_input('Nom du hackathon', value=hackathon.get('name') or '')
        event_date = st.date_input('Date de l’événement', value=parse_date(hackathon.get('event_date')) or date.today())
        description = st.text_area('Description', value=hackathon.get('description') or '')
        submitted = st.form_submit_button('Enregistrer le hackathon' if exists else 'Créer le hackathon')
    if submitted:
        if not name.strip():
            st.error('Le nom du hackathon est obligatoire.')
        else:
            save_hackathon(data, name.strip(), event_date.isoformat(), description.strip())


def add_team(data: dict[str, Any], team: str, title: str) -> None:
    if active_demo_mode():
        st.session_state['demo_pitches'].append({
            'id': 'demo-' + uuid.uuid4().hex[:8],
            'team': team,
            'title': title,
            'transcript': '',
            'summary': {},
        })
        flash('Équipe ajoutée (mode démo, conservée pour cette session).')
        st.rerun()
    try:
        db.create_team(get_client(), data['hackathon_id'], team, title)
    except SupabaseServiceError as exc:
        st.error(str(exc))
        return
    flash('Équipe « {} » ajoutée. Vous pouvez importer son pitch audio ci-dessous.'.format(team))
    st.rerun()


def render_teams(data: dict[str, Any]) -> None:
    st.subheader('Équipes')
    if not data.get('hackathon_id') and not active_demo_mode():
        st.info('Créez d’abord le hackathon pour ajouter des équipes.')
        return
    st.caption('{} équipe(s) enregistrée(s).'.format(len(data['pitches'])))
    with st.form('team-form'):
        team = st.text_input('Nom de l’équipe')
        title = st.text_input('Titre du projet')
        submitted = st.form_submit_button('Ajouter l’équipe')
    if submitted:
        if not team.strip() or not title.strip():
            st.error('Le nom de l’équipe et le titre du projet sont obligatoires.')
        else:
            add_team(data, team.strip(), title.strip())


def invite_juror(data: dict[str, Any], juror_id: str) -> None:
    try:
        db.invite_juror(get_client(), data['hackathon_id'], juror_id)
    except SupabaseServiceError as exc:
        st.error(str(exc))
        return
    flash('Juré invité. Il peut se connecter avec son compte pour évaluer les pitchs.')
    st.rerun()


def render_jurors(data: dict[str, Any]) -> None:
    st.subheader('Jurés')
    if active_demo_mode():
        st.info('Mode démo : le juré de démonstration est utilisé. L’invitation de jurés est désactivée.')
        return
    if not data.get('hackathon_id'):
        st.info('Créez d’abord le hackathon pour inviter des jurés.')
        return
    st.caption(
        'Chaque juré dispose de son propre compte. Saisissez l’identifiant (UUID) de son compte '
        'Supabase pour lui donner accès à ce hackathon.'
    )
    with st.form('juror-form'):
        juror_id = st.text_input('Identifiant du compte du juré')
        submitted = st.form_submit_button('Inviter le juré')
    if submitted:
        try:
            normalized = str(uuid.UUID(juror_id.strip()))
        except ValueError:
            st.error('Identifiant invalide : saisissez un UUID tel que 123e4567-e89b-12d3-a456-426614174000.')
            return
        invite_juror(data, normalized)


def save_criterion(
    data: dict[str, Any],
    rubric: dict[str, Any] | None,
    name: str,
    weight: float,
    max_score: int,
) -> None:
    if active_demo_mode():
        if rubric is None:
            st.session_state['demo_rubrics'].append({
                'id': 'demo-rubric-' + uuid.uuid4().hex[:8],
                'name': name,
                'weight': weight,
                'max_score': max_score,
            })
        elif any(str(r['id']) == str(rubric['id']) for r in st.session_state['demo_rubrics']):
            for item in st.session_state['demo_rubrics']:
                if str(item['id']) == str(rubric['id']):
                    item.update({'name': name, 'weight': weight, 'max_score': max_score})
        else:
            st.session_state['demo_rubric_edits'][str(rubric['id'])] = {
                'name': name, 'weight': weight, 'max_score': max_score,
            }
        flash('Critère enregistré (mode démo, conservé pour cette session).')
        st.rerun()
    try:
        client = get_client()
        if rubric is None:
            db.create_rubric(client, data['hackathon_id'], name, weight, max_score)
            message = 'Critère « {} » ajouté.'.format(name)
        else:
            db.update_rubric(client, rubric['id'], name, weight, max_score)
            message = 'Critère « {} » mis à jour.'.format(name)
    except SupabaseServiceError as exc:
        st.error(str(exc))
        return
    flash(message)
    st.rerun()


def delete_criterion(data: dict[str, Any], rubric: dict[str, Any]) -> None:
    if active_demo_mode():
        rid = str(rubric['id'])
        st.session_state['demo_rubrics'] = [r for r in st.session_state['demo_rubrics'] if str(r['id']) != rid]
        if rid not in st.session_state['demo_removed_rubric_ids']:
            st.session_state['demo_removed_rubric_ids'].append(rid)
        flash('Critère supprimé (mode démo).')
        st.rerun()
    try:
        db.delete_rubric(get_client(), rubric['id'])
    except SupabaseServiceError as exc:
        st.error(str(exc))
        return
    flash('Critère « {} » supprimé.'.format(rubric['name']))
    st.rerun()


def add_recommended_criteria(data: dict[str, Any]) -> None:
    existing = {r['name'].lower() for r in data['rubrics']}
    for name in RECOMMENDED_CRITERIA:
        if name.lower() in existing:
            continue
        if active_demo_mode():
            st.session_state['demo_rubrics'].append({
                'id': 'demo-rubric-' + uuid.uuid4().hex[:8],
                'name': name,
                'weight': 1.0,
                'max_score': SCORE_MAX,
            })
        else:
            try:
                db.create_rubric(get_client(), data['hackathon_id'], name, 1.0, SCORE_MAX)
            except SupabaseServiceError as exc:
                st.error(str(exc))
                return
    flash('Critères recommandés ajoutés. Ajustez les poids et l’échelle si nécessaire.')
    st.rerun()


def render_criteria(data: dict[str, Any]) -> None:
    st.subheader('Critères de notation pondérés')
    rubrics = data['rubrics']
    if rubrics:
        total_weight = sum(rubric_weight(r) for r in rubrics)
        st.dataframe(
            pd.DataFrame([
                {
                    'Critère': r['name'],
                    'Poids': rubric_weight(r),
                    'Part du total': '{:.0f} %'.format(rubric_weight(r) / total_weight * 100),
                    'Échelle': '0 à {}'.format(rubric_max(r)),
                }
                for r in rubrics
            ]),
            use_container_width=True,
            hide_index=True,
        )
        for rubric in rubrics:
            if st.button('Supprimer « {} »'.format(rubric['name']), key='del-' + str(rubric['id'])):
                delete_criterion(data, rubric)
    else:
        st.info('Aucun critère configuré. Les jurés ne peuvent pas noter tant qu’aucun critère n’existe.')
        if st.button('Ajouter les critères recommandés', disabled=not data.get('hackathon_id') and not active_demo_mode()):
            add_recommended_criteria(data)

    options: dict[str, dict[str, Any] | None] = {'Nouveau critère': None}
    for rubric in rubrics:
        options[rubric['name']] = rubric
    choice = st.selectbox('Critère à configurer', list(options), key='criterion-choice')
    selected = options[choice]
    key_suffix = str(selected['id']) if selected else 'new'
    with st.form('criterion-form-' + key_suffix):
        name = st.text_input('Nom du critère', value=selected['name'] if selected else '')
        weight = st.number_input(
            'Poids (supérieur à 0)', min_value=0.1, max_value=10.0, step=0.5,
            value=rubric_weight(selected) if selected else 1.0,
        )
        max_score = st.number_input(
            'Note maximale (échelle de 0 à cette valeur)', min_value=1, max_value=10, step=1,
            value=rubric_max(selected) if selected else SCORE_MAX,
        )
        submitted = st.form_submit_button('Enregistrer le critère' if selected else 'Ajouter le critère')
    if submitted:
        clean_name = name.strip()
        if not clean_name:
            st.error('Le nom du critère est obligatoire.')
        elif any(r['name'].lower() == clean_name.lower() and (selected is None or r['id'] != selected['id'])
                 for r in rubrics):
            st.error('Un critère porte déjà ce nom.')
        else:
            save_criterion(data, selected, clean_name, float(weight), int(max_score))


# ---------- Organizer: pitch intake (audio -> RodiumAI -> storage) ----------

def render_pitch_intake(data: dict[str, Any]) -> None:
    st.subheader('Nouveau pitch : transcription et synthèse')
    st.caption('Importez l’enregistrement d’un pitch. RodiumAI produit la transcription puis une synthèse structurée pour les jurés.')
    summary_model = st.selectbox(
        'Modèle de synthèse',
        list(SUPPORTED_SUMMARY_MODELS),
        index=list(SUPPORTED_SUMMARY_MODELS).index(settings.summary_model)
        if settings.summary_model in SUPPORTED_SUMMARY_MODELS else 0,
        key='summary-model',
    )
    st.caption('Modèle de transcription : {}'.format(settings.stt_model))
    if active_demo_mode():
        st.info('Mode démo : aucun appel à RodiumAI, la transcription et la synthèse sont simulées.')
    elif not rodium.api_ready():
        st.warning('Clé RODIUM_API_KEY absente : la transcription et la synthèse seront simulées.')
    if not active_demo_mode() and not current_user_id():
        st.info('Connectez-vous dans la barre latérale pour enregistrer un pitch dans Supabase.')
        return
    if not active_demo_mode() and not data.get('hackathon_id'):
        st.info('Créez d’abord le hackathon pour importer un pitch.')
        return
    col_team, col_title = st.columns(2)
    team = col_team.text_input('Équipe', key='intake-team')
    title = col_title.text_input('Titre du projet', key='intake-title')
    audio_file = st.file_uploader(
        'Enregistrement audio (maximum {} Mo)'.format(settings.max_audio_mb),
        type=AUDIO_TYPES,
        key='intake-audio',
    )
    ready = audio_file is not None and bool(team.strip()) and bool(title.strip())
    if st.button('Transcrire et résumer', type='primary', disabled=not ready):
        process_pitch_upload(data, team.strip(), title.strip(), audio_file, summary_model)


def process_pitch_upload(data: dict[str, Any], team: str, title: str, audio_file: Any, summary_model: str) -> None:
    demo = active_demo_mode()
    audio = audio_file.getvalue()
    try:
        rodium.validate_audio(audio_file.name, len(audio), settings.max_audio_mb, audio=audio)
    except rodium.RodiumServiceError as exc:
        st.error(str(exc))
        return

    progress = st.progress(10, text='Transcription de l’audio en cours…')
    try:
        if demo:
            transcript_text = rodium.mock_transcript(audio_file.name)
            summary_data = rodium.mock_summary(transcript_text)
            result = {
                'transcript': transcript_text,
                'transcript_source': rodium.SOURCE_MOCK,
                'stt_model': settings.stt_model,
                'summary': summary_data,
                'summary_source': rodium.SOURCE_MOCK,
                'summary_model': summary_model,
                'warnings': ['Mode démo actif : transcription et synthèse simulées, aucun appel à RodiumAI.'],
            }
        else:
            result = rodium.process_pitch_audio(
                audio, audio_file.name,
                stt_model=settings.stt_model,
                summary_model=summary_model,
            )
        progress.progress(80, text='Enregistrement du pitch…')
        save_pitch(data, team, title, audio, audio_file.name, result)
    except (rodium.RodiumServiceError, SupabaseServiceError) as exc:
        progress.empty()
        st.error(str(exc))
        return
    progress.progress(100, text='Traitement terminé.')

    st.session_state['last_processed'] = {
        'team': team,
        'title': title,
        'result': result,
        'saved_to': 'la session (mode démo)' if demo else 'Supabase',
    }
    st.rerun()


def save_pitch(data: dict[str, Any], team: str, title: str, audio: bytes, filename: str, result: dict[str, Any]) -> None:
    warnings = result['warnings']
    if active_demo_mode():
        st.session_state['demo_pitches'].append({
            'id': 'demo-' + uuid.uuid4().hex[:8],
            'team': team,
            'title': title,
            'transcript': result['transcript'],
            'summary': result['summary'],
        })
        return
    client = get_client()
    hackathon_id = data.get('hackathon_id')
    if not hackathon_id:
        raise SupabaseServiceError('Aucun hackathon trouvé : créez-en un avant d’ajouter un pitch.')
    audio_path = None
    try:
        audio_path = pitch_store.upload_audio(client, hackathon_id, filename, audio)
    except SupabaseServiceError as exc:
        warnings.append('Audio non conservé, le pitch est enregistré sans fichier audio : {}'.format(exc))
    # An existing team registered without media is completed instead of duplicated.
    existing = next(
        (p for p in data['pitches'] if p['team'].strip().lower() == team.lower() and not p.get('transcript')),
        None,
    )
    if existing:
        db.update_pitch_media(client, existing['id'], audio_path, result['transcript'], result['summary'])
    else:
        pitch_store.create_pitch(client, hackathon_id, team, title, audio_path, result['transcript'], result['summary'])


def render_last_processed() -> None:
    processed = st.session_state.get('last_processed')
    if not processed:
        return
    result = processed['result']
    st.success('Pitch « {} » ({}) enregistré dans {}.'.format(processed['title'], processed['team'], processed['saved_to']))
    for warning in result['warnings']:
        st.warning(warning)
    st.caption('Modèle de synthèse utilisé : {} · Source : {}'.format(
        result['summary_model'],
        'RodiumAI' if result['summary_source'] == rodium.SOURCE_RODIUMAI else 'simulation',
    ))
    st.markdown('**Transcription** (source : {})'.format(
        'RodiumAI' if result['transcript_source'] == rodium.SOURCE_RODIUMAI else 'simulation'))
    st.write(result['transcript'])
    st.markdown('**Synthèse structurée**')
    render_summary(result['summary'])
    if st.button('Masquer ce résultat'):
        st.session_state['last_processed'] = None
        st.rerun()


def render_organizer(data: dict[str, Any]) -> None:
    st.header('Espace organisateur')
    if not active_demo_mode() and not current_user_id():
        st.info('Connectez-vous dans la barre latérale pour gérer le hackathon.')
        return
    render_dashboard(data)
    st.divider()
    render_hackathon_form(data)
    render_teams(data)
    render_jurors(data)
    st.divider()
    render_criteria(data)
    st.divider()
    render_pitch_intake(data)
    render_last_processed()
    st.divider()
    render_rankings(data)


# ---------- Juror view ----------

def load_saved_evaluation(data: dict[str, Any], pitch_id: str) -> dict[str, Any]:
    """Return the juror's stored scores and comment for a pitch."""
    session_saved = st.session_state['saved_scores'].get(pitch_id)
    if session_saved:
        return session_saved
    if active_demo_mode():
        for evaluation in data['evaluations']:
            if evaluation['juror_id'] == DEMO_JUROR_ID and str(evaluation['pitch_id']) == pitch_id:
                return {'scores': evaluation.get('scores', {}), 'comment': evaluation.get('comment', '')}
        return {'scores': {}, 'comment': ''}
    try:
        return db.fetch_juror_evaluation(get_client(), pitch_id, current_user_id())
    except SupabaseServiceError as exc:
        st.error(str(exc))
        return {'scores': {}, 'comment': ''}


def weighted_total(rubrics: list[dict[str, Any]], scores: dict[Any, int]) -> float:
    return float(sum(scores.get(r['id'], 0) * rubric_weight(r) for r in rubrics))


def max_weighted_total(rubrics: list[dict[str, Any]]) -> float:
    return float(sum(rubric_max(r) * rubric_weight(r) for r in rubrics))


def render_pitch_material(pitch: dict[str, Any]) -> None:
    col_left, col_right = st.columns(2)
    with col_left:
        st.subheader('Audio et transcription')
        audio_path = pitch.get('audio_path')
        if audio_path and not active_demo_mode():
            try:
                st.audio(db.signed_audio_url(get_client(), audio_path, SIGNED_URL_TTL_S))
            except SupabaseServiceError as exc:
                st.warning(str(exc))
        else:
            st.info('Aucun enregistrement audio disponible pour ce pitch.')
        st.markdown('**Transcription complète**')
        transcript = pitch.get('transcript') or 'Transcription non disponible pour ce pitch.'
        with st.container():
            st.write(transcript)
    with col_right:
        st.subheader('Synthèse')
        render_summary(pitch.get('summary') or {})


def validate_frontend_scores(
    rubrics: list[dict[str, Any]],
    raw_scores: dict[Any, Any],
) -> tuple[dict[str, int], list[str]]:
    try:
        return db.validate_evaluation_payload(raw_scores, rubrics=rubrics), []
    except SupabaseServiceError as exc:
        return {}, [str(exc)]


def save_evaluation(
    pitch_id: str,
    rubrics: list[dict[str, Any]],
    raw_scores: dict[Any, Any],
    comment: str,
) -> None:
    clean_scores, errors = validate_frontend_scores(rubrics, raw_scores)
    if errors:
        for error in errors:
            st.error(error)
        return

    if active_demo_mode():
        st.session_state['saved_scores'][pitch_id] = {
            'scores': clean_scores,
            'comment': comment,
        }
        flash('Évaluation enregistrée (mode démo, conservée pour cette session).')
        st.rerun()

    try:
        db.save_juror_evaluation(
            get_client(),
            pitch_id,
            current_user_id(),
            clean_scores,
            comment,
            rubrics=rubrics,
        )
    except SupabaseServiceError as exc:
        st.error(str(exc))
        return
    flash('Évaluation enregistrée.')
    st.rerun()


def render_evaluation(data: dict[str, Any], pitch: dict[str, Any]) -> None:
    rubrics = data['rubrics']
    st.subheader('Grille d’évaluation')
    st.info(
        'Confidentialité : vos notes et commentaires sont visibles uniquement par vous. '
        'L’organisateur ne voit que des agrégats.'
    )
    if not rubrics:
        st.info('L’organisateur n’a pas encore configuré de critères de notation.')
        return
    pitch_id = str(pitch['id'])
    saved = load_saved_evaluation(data, pitch_id)
    saved_scores = saved.get('scores', {})

    raw_scores: dict[str, int] = {}
    with st.form('evaluation-form-{}'.format(pitch_id)):
        for rubric in rubrics:
            rid = str(rubric['id'])
            max_value = rubric_max(rubric)
            saved_value = saved_scores.get(rid, saved_scores.get(rubric['id'], DEFAULT_SCORE))
            default = min(max(int(saved_value), SCORE_MIN), max_value)
            raw_scores[rid] = st.slider(
                '{} (sur {}, poids {:g})'.format(rubric['name'], max_value, rubric_weight(rubric)),
                min_value=SCORE_MIN,
                max_value=max_value,
                value=default,
                key='score-{}-{}'.format(pitch_id, rid),
            )

        comment = st.text_area(
            'Commentaire (facultatif)',
            value=saved.get('comment', ''),
            key='comment-' + pitch_id,
        )
        submitted = st.form_submit_button('Enregistrer l’évaluation', type='primary')

    total = weighted_total(rubrics, raw_scores)
    maximum = max_weighted_total(rubrics)
    col_total, col_percent = st.columns(2)
    col_total.metric('Total pondéré', '{:.1f} / {:.1f}'.format(total, maximum))
    col_percent.metric('Taux d’atteinte', '{:.0f} %'.format(total / maximum * 100 if maximum else 0))

    if submitted:
        save_evaluation(pitch_id, rubrics, raw_scores, comment)


def render_juror(data: dict[str, Any]) -> None:
    st.header('Espace juré')
    if not active_demo_mode() and not current_user_id():
        st.info('Connectez-vous dans la barre latérale pour évaluer les pitchs.')
        return
    if not data['pitches']:
        st.info('Aucun pitch n’est disponible pour le moment.')
        return
    pitches_by_label = {'{} ({})'.format(p['title'], p['team']): p for p in data['pitches']}
    choice = st.selectbox('Pitch à évaluer', list(pitches_by_label.keys()))
    pitch = pitches_by_label[choice]

    render_pitch_material(pitch)
    st.divider()
    render_evaluation(data, pitch)


def render_body(role: str, data: dict[str, Any]) -> None:
    show_flash()
    if role == ROLE_ORGANIZER:
        render_organizer(data)
    else:
        render_juror(data)


init_state()
render_header()
selected_role = render_sidebar()
render_body(selected_role, load_data())
