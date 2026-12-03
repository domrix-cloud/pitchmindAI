# PitchMind AI - Streamlit entry point.
# Run with: streamlit run app.py
from __future__ import annotations

import json
from typing import Any

import pandas as pd
import streamlit as st

from config import DEMO_DATA_PATH, settings
from services import supabase_client as db
from services.supabase_client import SupabaseServiceError

APP_TITLE = 'PitchMind AI'
APP_SUBTITLE = 'Aide à l’évaluation équitable des pitchs de hackathon'
ROLE_ORGANIZER = 'Organisateur'
ROLE_JUROR = 'Juré'
DEMO_JUROR_ID = 'juror-demo-1'
SUMMARY_FIELDS = [
    ('problem', 'Problème'),
    ('solution', 'Solution'),
    ('target_audience', 'Public cible'),
    ('business_model', 'Modèle économique'),
]
SCORE_MIN = 0
SCORE_MAX = 5
DEFAULT_SCORE = 3
TRANSCRIPT_PREVIEW_CHARS = 400

st.set_page_config(page_title=APP_TITLE, page_icon='🎯', layout='wide')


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
    st.session_state.setdefault('juror_id', None)
    st.session_state.setdefault('last_error', None)


def live_configured() -> bool:
    return settings.supabase_configured


def active_demo_mode() -> bool:
    # Demo mode is forced on whenever Supabase is not configured.
    return bool(st.session_state.get('demo_mode')) or not live_configured()


def get_client() -> Any:
    if st.session_state['client'] is None:
        st.session_state['client'] = db.new_client()
    return st.session_state['client']


def load_live_data() -> dict[str, Any]:
    client = get_client()
    hackathons = db.fetch_hackathons(client)
    if not hackathons:
        return {'hackathon_id': None, 'pitches': [], 'rubrics': [], 'evaluations': [], 'scores': {}}
    hackathon_id = hackathons[0]['id']
    pitches = [
        {
            'id': p['id'],
            'team': p.get('team_name', ''),
            'title': p.get('title', ''),
            'transcript': p.get('transcript') or '',
            'summary': p.get('summary') or {},
        }
        for p in db.fetch_pitches(client, hackathon_id)
    ]
    rubrics = db.fetch_rubrics(client, hackathon_id)
    scores = db.fetch_score_summary(client, hackathon_id)
    return {
        'hackathon_id': hackathon_id,
        'pitches': pitches,
        'rubrics': rubrics,
        'evaluations': [],
        'scores': scores,
    }


def load_data() -> dict[str, Any]:
    """Return live data when connected, otherwise demo data. Errors fall back to demo."""
    if active_demo_mode():
        data = load_demo_data()
        return {
            'hackathon_id': data['hackathon']['id'],
            'pitches': data['pitches'],
            'rubrics': data['rubrics'],
            'evaluations': data['evaluations'],
            'scores': {},
        }
    try:
        return load_live_data()
    except SupabaseServiceError as exc:
        st.session_state['last_error'] = str(exc)
        return load_data_fallback()


def load_data_fallback() -> dict[str, Any]:
    data = load_demo_data()
    return {
        'hackathon_id': data['hackathon']['id'],
        'pitches': data['pitches'],
        'rubrics': data['rubrics'],
        'evaluations': data['evaluations'],
        'scores': {},
    }


# ---------- Layout ----------

def render_status() -> None:
    col_demo, col_supabase, col_rodium = st.columns(3)
    with col_demo:
        if active_demo_mode():
            st.info('Mode Démo actif')
        else:
            st.success('Mode Démo désactivé')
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
        if settings.rodiumai_configured:
            st.success('RodiumAI configuré')
        else:
            st.warning('RodiumAI non configuré')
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
        role = st.radio('Rôle', [ROLE_ORGANIZER, ROLE_JUROR], key='role')
        st.toggle(
            'Mode Démo',
            key='demo_mode',
            help='Utilise les données locales et n’appelle pas Supabase.',
        )
        if not active_demo_mode() and role == ROLE_JUROR:
            render_login()
    return role


def render_login() -> None:
    st.subheader('Connexion juré')
    if st.session_state['juror_id']:
        st.success('Connecté')
        if st.button('Se déconnecter'):
            st.session_state['juror_id'] = None
            st.session_state['client'] = None
            st.rerun()
        return
    with st.form('login-form'):
        email = st.text_input('Courriel')
        password = st.text_input('Mot de passe', type='password')
        submitted = st.form_submit_button('Se connecter')
    if submitted:
        try:
            client = get_client()
            st.session_state['juror_id'] = db.sign_in(client, email, password)
            st.rerun()
        except SupabaseServiceError as exc:
            st.error(str(exc))


def render_organizer(data: dict[str, Any]) -> None:
    st.header('Espace organisateur')
    pitches = data['pitches']
    scores = data['scores']
    evaluations = data['evaluations']

    if active_demo_mode():
        evaluator_ids = {e['juror_id'] for e in evaluations}
        evaluated_pitches = {e['pitch_id'] for e in evaluations}
    else:
        evaluator_ids = None
        evaluated_pitches = set(scores.keys())

    col_pitches, col_evaluated, col_criteria = st.columns(3)
    col_pitches.metric('Pitchs', len(pitches))
    col_evaluated.metric(
        'Pitchs évalués' if not active_demo_mode() else 'Jurés ayant évalué',
        len(evaluated_pitches) if not active_demo_mode() else len(evaluator_ids),
    )
    col_criteria.metric('Critères', len(data['rubrics']))

    st.subheader('Pitchs et statut des évaluations')
    rows = []
    for pitch in pitches:
        if active_demo_mode():
            pitch_evals = [e for e in evaluations if e['pitch_id'] == pitch['id']]
            juror_count = len({e['juror_id'] for e in pitch_evals})
            avg = None
        else:
            agg = scores.get(pitch['id'], {})
            juror_count = agg.get('evaluators', 0)
            avg = agg.get('avg_score')
        rows.append({
            'Équipe': pitch['team'],
            'Titre': pitch['title'],
            'Transcription': 'Disponible' if pitch.get('transcript') else 'En attente',
            'Synthèse': 'Disponible' if pitch.get('summary') else 'En attente',
            'Jurés ayant évalué': juror_count,
            'Score moyen': avg if avg is not None else '-',
            'Statut': 'Évalué' if juror_count else 'Non évalué',
        })
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    st.caption('Seuls les agrégats sont affichés. Les notes individuelles des jurés ne sont pas visibles pour l’organisateur.')

    st.subheader('Gestion du hackathon')
    st.info('Ces actions seront branchées sur Supabase une fois le flux de création en place.')
    col_a, col_b, col_c = st.columns(3)
    with col_a:
        st.button('Créer un hackathon', disabled=True, use_container_width=True)
        st.button('Ajouter une équipe', disabled=True, use_container_width=True)
    with col_b:
        st.button('Importer un pitch audio', disabled=True, use_container_width=True)
        st.button('Inviter un juré', disabled=True, use_container_width=True)
    with col_c:
        st.button('Configurer les critères', disabled=True, use_container_width=True)
        st.button('Valider le classement', disabled=True, use_container_width=True)


def current_juror_id() -> str | None:
    if active_demo_mode():
        return DEMO_JUROR_ID
    return st.session_state.get('juror_id')


def load_saved_evaluation(data: dict[str, Any], pitch_id: str) -> dict[str, Any]:
    """Return the juror's stored scores and comment for a pitch."""
    session_saved = st.session_state['saved_scores'].get(pitch_id)
    if session_saved:
        return session_saved
    if active_demo_mode():
        for evaluation in data['evaluations']:
            if evaluation['juror_id'] == DEMO_JUROR_ID and evaluation['pitch_id'] == pitch_id:
                return {'scores': evaluation.get('scores', {}), 'comment': evaluation.get('comment', '')}
        return {'scores': {}, 'comment': ''}
    try:
        return db.fetch_juror_evaluation(get_client(), pitch_id, current_juror_id())
    except SupabaseServiceError as exc:
        st.error(str(exc))
        return {'scores': {}, 'comment': ''}


def weighted_total(rubrics: list[dict[str, Any]], scores: dict[str, int]) -> float:
    return float(sum(scores.get(r['id'], 0) * r.get('weight', 1) for r in rubrics))


def max_weighted_total(rubrics: list[dict[str, Any]]) -> float:
    return float(sum(SCORE_MAX * r.get('weight', 1) for r in rubrics))


def render_pitch_material(pitch: dict[str, Any]) -> None:
    col_left, col_right = st.columns(2)
    with col_left:
        st.subheader('Audio et transcription')
        st.info('La lecture audio sera disponible avec le stockage Supabase. Aucun fichier audio n’est disponible pour ce pitch.')
        transcript = pitch.get('transcript') or 'Transcription non disponible.'
        if len(transcript) > TRANSCRIPT_PREVIEW_CHARS:
            st.write(transcript[:TRANSCRIPT_PREVIEW_CHARS] + '…')
            with st.expander('Transcription complète'):
                st.write(transcript)
        else:
            st.write(transcript)
    with col_right:
        st.subheader('Synthèse')
        summary = pitch.get('summary') or {}
        if not summary:
            st.info('Synthèse non disponible.')
        for key, label in SUMMARY_FIELDS:
            st.markdown('**{}** : {}'.format(label, summary.get(key, '-')))


def save_evaluation(pitch_id: str, scores: dict[str, int], comment: str) -> None:
    if active_demo_mode():
        st.session_state['saved_scores'][pitch_id] = {'scores': scores, 'comment': comment}
        st.success('Note enregistrée (mode démo, conservée pour cette session).')
        return
    try:
        db.save_juror_evaluation(get_client(), pitch_id, current_juror_id(), scores, comment)
        st.session_state['saved_scores'][pitch_id] = {'scores': scores, 'comment': comment}
        st.success('Note enregistrée dans Supabase.')
    except SupabaseServiceError as exc:
        st.error('Enregistrement impossible : ' + str(exc))


def render_evaluation_form(data: dict[str, Any], pitch: dict[str, Any]) -> None:
    rubrics = data['rubrics']
    pitch_id = pitch['id']
    saved = load_saved_evaluation(data, pitch_id)
    saved_scores = saved.get('scores', {})

    st.subheader('Grille d’évaluation')
    st.caption('Vos notes sont personnelles et ne sont visibles que par vous.')
    with st.form('evaluation-form-' + str(pitch_id)):
        scores: dict[str, int] = {}
        for rubric in rubrics:
            default = int(saved_scores.get(rubric['id'], DEFAULT_SCORE))
            scores[rubric['id']] = st.slider(
                rubric['name'],
                min_value=SCORE_MIN,
                max_value=SCORE_MAX,
                value=default,
                key='score-{}-{}'.format(pitch_id, rubric['id']),
            )
        comment = st.text_area('Commentaire', value=saved.get('comment', ''), key='comment-' + str(pitch_id))
        submitted = st.form_submit_button('Enregistrer mes notes')

    if submitted:
        save_evaluation(pitch_id, scores, comment)

    total = weighted_total(rubrics, scores)
    st.metric('Total pondéré', '{:.1f} / {:.1f}'.format(total, max_weighted_total(rubrics)))


def render_juror(data: dict[str, Any]) -> None:
    st.header('Espace juré')
    if not active_demo_mode() and not current_juror_id():
        st.info('Connectez-vous dans la barre latérale pour évaluer les pitchs.')
        return
    if not data['pitches']:
        st.info('Aucun pitch disponible.')
        return
    pitches_by_label = {'{} ({})'.format(p['title'], p['team']): p for p in data['pitches']}
    choice = st.selectbox('Pitch à évaluer', list(pitches_by_label.keys()))
    pitch = pitches_by_label[choice]

    render_pitch_material(pitch)
    st.divider()
    render_evaluation_form(data, pitch)


def render_body(role: str, data: dict[str, Any]) -> None:
    if role == ROLE_ORGANIZER:
        render_organizer(data)
    else:
        render_juror(data)


init_state()
render_header()
selected_role = render_sidebar()
render_body(selected_role, load_data())
