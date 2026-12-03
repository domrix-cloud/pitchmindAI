# PitchMind AI

PitchMind AI est un logiciel d'aide à l'évaluation pour hackathons. Il utilise la transcription automatique (STT) et la génération de résumés par IA via l'API RodiumAI afin d'aider les jurés à évaluer les pitchs de manière équitable et structurée.

L'évaluation finale reste entièrement humaine : l'IA fournit une structure et une synthèse, jamais un verdict.

## Table des matières

1. Vue d'ensemble
2. Périmètre fonctionnel du MVP
3. Architecture
4. Stack technique
5. Installation et configuration
6. Rôles et permissions
7. Mode démo
8. Workflow du hackathon
9. Sécurité et conservation des données
10. Statut de développement

## 1. Vue d'ensemble

PitchMind AI permet à un organisateur de hackathon de :
- créer un hackathon, ses équipes et ses critères d'évaluation ;
- importer ou enregistrer les pitchs ;
- faire transcrire et résumer automatiquement chaque pitch (problème, solution, public cible, modèle économique, etc.) ;
- inviter des jurés qui consultent transcriptions et résumés et saisissent leurs notes ;
- calculer le classement et le valider.

## 2. Périmètre fonctionnel du MVP

Inclus :
- CRUD des hackathons, équipes et critères ;
- traitement IA (transcription et résumé) des pitchs ;
- évaluation par les jurés (notes et commentaires individuels) ;
- calcul et validation du classement ;
- suppression des données.

Exclus : export PDF, RAG, agents autonomes.

## 3. Architecture

- Application : Streamlit (Python), logique métier Python intégrée à l'application.
- Base de données et authentification : Supabase (PostgreSQL) avec Row Level Security (RLS) activée sur toutes les tables.
- Stockage : buckets Supabase privés pour les fichiers audio.
- Services IA : API RodiumAI pour la transcription (STT) et les résumés (LLM). Les modèles sont configurés par variables d'environnement.
- Hébergement : Render, en HTTPS.

Flux principal : Configuration (équipes, critères) → Enregistrement ou import → Traitement IA (transcription, résumé) → Évaluation par les jurés → Calcul et validation du classement → Suppression.

## 4. Stack technique

| Composant | Technologie |
|---|---|
| Interface et logique | Streamlit, Python |
| Base de données, auth, stockage | Supabase (PostgreSQL, RLS, buckets privés) |
| IA (STT et résumés) | RodiumAI API |
| Hébergement | Render (HTTPS) |

## 5. Installation et configuration

### Prérequis
- Python 3.10 ou supérieur
- Un projet Supabase
- Un accès à l'API RodiumAI

### Installation locale

```bash
git clone https://github.com/domrix-cloud/pitchmindAI.git
cd pitchmindAI
python -m venv .venv
source .venv/bin/activate  # Windows : .venv\Scripts\activate
pip install -r requirements.txt
```

### Variables d'environnement

Aucune clé sensible ne doit être versionnée dans le dépôt. Les secrets sont fournis via des variables d'environnement (en local via un fichier `.env` non versionné, sur Render via le tableau de bord).

| Variable | Description |
|---|---|
| `SUPABASE_URL` | URL du projet Supabase |
| `SUPABASE_ANON_KEY` | Clé publique Supabase (soumise à RLS) |
| `SUPABASE_SERVICE_ROLE_KEY` | Clé de service Supabase (serveur uniquement, jamais exposée au client) |
| `RODIUMAI_API_KEY` | Clé d'API RodiumAI |
| `RODIUMAI_BASE_URL` | URL de base de l'API RodiumAI |
| `STT_MODEL` | Modèle de transcription (STT) |
| `SUMMARY_MODEL` | Modèle de résumé |
| `MAX_AUDIO_MB` | Taille maximale d'un fichier audio (Mo) |
| `MAX_AUDIO_SECONDS` | Durée maximale d'un fichier audio (secondes) |
| `DEMO_MODE` | Active le mode démo (`true` / `false`) |

Exemple de fichier `.env` (à ne pas versionner) :

```env
SUPABASE_URL=
SUPABASE_ANON_KEY=
SUPABASE_SERVICE_ROLE_KEY=
RODIUMAI_API_KEY=
RODIUMAI_BASE_URL=
STT_MODEL=
SUMMARY_MODEL=
MAX_AUDIO_MB=
MAX_AUDIO_SECONDS=
DEMO_MODE=false
```

### Lancement

```bash
streamlit run app.py
```

## 6. Rôles et permissions

### Organisateur
- Gère les hackathons, les équipes, les critères d'évaluation et les comptes jurés.
- Valide le classement.
- Supprime les données.
- Ne peut pas consulter les notes individuelles des jurés.

### Juré
- Consulte les transcriptions et les résumés des pitchs qui lui sont assignés.
- Saisit ses notes et commentaires individuels.
- Ne peut pas consulter les notes des autres jurés ni le classement final avant validation.

Les permissions sont appliquées au niveau de la base de données via les politiques RLS de Supabase.

## 7. Mode démo

Le mode démo est obligatoire dans le MVP. Si l'API RodiumAI est indisponible ou en erreur, il permet de présenter les fonctionnalités à partir de transcriptions et résumés pré-traités, stockés localement dans le dépôt. Il s'active avec `DEMO_MODE=true`.

## 8. Workflow du hackathon

1. Configuration : création du hackathon, des équipes et des critères, invitation des jurés.
2. Enregistrement ou import : ajout des pitchs (fichiers audio soumis aux limites `MAX_AUDIO_MB` et `MAX_AUDIO_SECONDS`).
3. Traitement : transcription et résumé automatiques via RodiumAI (ou mode démo).
4. Évaluation : chaque juré consulte les résumés et saisit ses notes.
5. Classement : calcul du classement, puis validation par l'organisateur.
6. Suppression : effacement des données selon la politique de conservation.

## 9. Sécurité et conservation des données

- RLS activée sur toutes les tables Supabase.
- Aucune clé secrète dans le code ni dans le dépôt GitHub.
- HTTPS pour l'ensemble des échanges.
- Secrets gérés en variables d'environnement sur Render.
- Conservation limitée : 30 jours pour les fichiers audio, 90 jours pour les textes et évaluations.

## 10. Statut de développement

Le MVP couvre le CRUD des hackathons, le traitement IA, l'évaluation et le classement. Les fonctionnalités d'export PDF, de RAG et d'agents autonomes ne sont pas incluses.
