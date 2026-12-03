# PitchMind AI - Streamlit entry point.
# Run with: streamlit run app.py
from __future__ import annotations

import json
from typing import Any

import pandas as pd
import streamlit as st

from config import DEMO_DATA_PATH, settings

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


@st.cache_data
def load_demo_data() -> dict[str, Any]:
    with open(DEMO_DATA_PATH, encoding='utf-8') as fh:
        return json.load(fh)


def init_state() -> None:
    st.session_state.setdefault('role', ROLE_ORGANIZER)
    st.session_state.setdefault('demo_mode', settings.effective_demo_mode)
    st.session_state.setdefault('saved_scores', {})


def active_demo_mode() -> bool:
    # Demo mode is forced on while Supabase or RodiumAI are not configured.
    live_configured = settings.supabase_configured and settings.rodiumai_configured
    return bool(st.session_state.get('demo_mode')) or not live_configured


def render_status() -> None:
    col_demo, col_supabase, col_rodium = st.columns(3)
    with col_demo:
        if active_demo_mode():
            st.info('Mode Démo actif')
        else:
            st.warning('Mode Démo désactivé')
    with col_supabase:
        if settings.supabase_configured:
            st.success('Supabase configuré')
        else:
            st.warning('Supabase non configuré')
    with col_rodium:
        if settings.rodiumai_configured:
            st.success('RodiumAI configuré')
        else:
            st.warning('RodiumAI non configuré')
    st.caption('Les données affichées proviennent de data/demo_data.json. La lecture live sera branchée sur Supabase.')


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
            help='Utilise les données locales et n’appelle ni Supabase ni RodiumAI.',
        )
    return role


def render_organizer(data: dict[str, Any]) -> None:
    st.header('Espace organisateur')
    pitches = data['pitches']
    evaluations = data['evaluations']

    jurors_who_evaluated = {e['juror_id'] for e in evaluations}
    col_pitches, col_jurors, col_criteria = st.columns(3)
    col_pitches.metric('Pitchs', len(pitches))
    col_jurors.metric('Jurés ayant évalué', len(jurors_who_evaluated))
    col_criteria.metric('Critères', len(data['rubrics']))

    st.subheader('Pitchs et statut des évaluations')
    rows = []
    for pitch in pitches:
        pitch_evaluations = [e for e in evaluations if e['pitch_id'] == pitch['id']]
        rows.append({
            'Équipe': pitch['team'],
            'Titre': pitch['title'],
            'Transcription': 'Disponible' if pitch.get('transcript') else 'En attente',
            'Synthèse': 'Disponible' if pitch.get('summary') else 'En attente',
            'Jurés ayant évalué': len({e['juror_id'] for e in pitch_evaluations}),
            'Statut': 'Évalué' if pitch_evaluations else 'Non évalué',
        })
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    st.caption('Les notes individuelles des jurés ne sont pas affichées à l’organisateur.')

    st.subheader('Gestion du hackathon')
    st.info('Ces actions seront branchées sur Supabase une fois la base configurée.')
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


def find_demo_evaluation(data: dict[str, Any], pitch_id: str) -> dict[str, Any] | None:
    for evaluation in data['evaluations']:
        if evaluation['juror_id'] == DEMO_JUROR_ID and evaluation['pitch_id'] == pitch_id:
            return evaluation
    return None


def weighted_total(rubrics: list[dict[str, Any]], scores: dict[str, int]) -> float:
    return float(sum(scores.get(r['id'], 0) * r.get('weight', 1) for r in rubrics))


def max_weighted_total(rubrics: list[dict[str, Any]]) -> float:
    return float(sum(SCORE_MAX * r.get('weight', 1) for r in rubrics))


def render_pitch_material(pitch: dict[str, Any]) -> None:
    col_left, col_right = st.columns(2)
    with col_left:
        st.subheader('Audio et transcription')
        st.info('Aucun fichier audio en mode démo. La lecture audio sera disponible avec le stockage Supabase.')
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


def render_evaluation_form(data: dict[str, Any], pitch: dict[str, Any]) -> None:
    rubrics = data['rubrics']
    pitch_id = pitch['id']
    saved = st.session_state['saved_scores'].get(pitch_id)
    prefill = find_demo_evaluation(data, pitch_id) or {}
    prefill_scores = prefill.get('scores', {})

    st.subheader('Grille d’évaluation')
    st.caption('Vos notes sont personnelles et ne sont visibles que par vous.')
    with st.form('evaluation-form-' + pitch_id):
        scores: dict[str, int] = {}
        for rubric in rubrics:
            default = prefill_scores.get(rubric['id'], DEFAULT_SCORE)
            if saved:
                default = saved['scores'].get(rubric['id'], default)
            scores[rubric['id']] = st.slider(
                rubric['name'],
                min_value=SCORE_MIN,
                max_value=SCORE_MAX,
                value=default,
                key='score-{}-{}'.format(pitch_id, rubric['id']),
            )
        default_comment = saved['comment'] if saved else prefill.get('comment', '')
        comment = st.text_area('Commentaire', value=default_comment, key='comment-' + pitch_id)
        submitted = st.form_submit_button('Enregistrer mes notes')

    if submitted:
        st.session_state['saved_scores'][pitch_id] = {'scores': scores, 'comment': comment}
        st.success('Notes enregistrées pour cette session. La persistance Supabase sera ajoutée ensuite.')

    total = weighted_total(rubrics, scores)
    st.metric('Total pondéré', '{:.1f} / {:.1f}'.format(total, max_weighted_total(rubrics)))


def render_juror(data: dict[str, Any]) -> None:
    st.header('Espace juré')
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
render_body(selected_role, load_demo_data())
