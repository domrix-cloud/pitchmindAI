"""Configuration loader for PitchMind AI.

Reads environment variables (optionally from a .env file) and exposes a
single immutable Settings object. Demo mode is forced on when required
external credentials are missing, so the app always runs out of the box.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent / ".env")
except ImportError:  # python-dotenv not installed: rely on process env only
    pass

BASE_DIR = Path(__file__).resolve().parent
DEMO_DATA_PATH = BASE_DIR / "data" / "demo_data.json"

DEFAULT_RODIUM_BASE_URL = "https://api.rodiumai.io/v1"
DEFAULT_STT_MODEL = "google/gemini-3.5-transcribe"
DEFAULT_SUMMARY_MODEL = "openai/gpt-4o-mini"
SUPPORTED_SUMMARY_MODELS = ("openai/gpt-4o-mini", "anthropic/claude-haiku-5-5")


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    supabase_url: str
    supabase_anon_key: str
    supabase_service_role_key: str
    rodiumai_api_key: str
    rodiumai_base_url: str
    stt_model: str
    summary_model: str
    max_audio_mb: int
    max_audio_seconds: int
    demo_mode: bool

    @property
    def supabase_configured(self) -> bool:
        return bool(self.supabase_url and self.supabase_anon_key)

    @property
    def rodiumai_configured(self) -> bool:
        return bool(self.rodiumai_api_key and self.rodiumai_base_url)

    @property
    def effective_demo_mode(self) -> bool:
        """Demo mode is active if requested or if the live APIs are not configured."""
        return self.demo_mode or not (self.supabase_configured and self.rodiumai_configured)


def load_settings() -> Settings:
    return Settings(
        supabase_url=os.getenv("SUPABASE_URL", "").strip(),
        supabase_anon_key=os.getenv("SUPABASE_ANON_KEY", "").strip(),
        supabase_service_role_key=os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip(),
        # RODIUM_API_KEY is the primary name; RODIUMAI_API_KEY is kept for backwards compatibility.
        rodiumai_api_key=(os.getenv("RODIUM_API_KEY") or os.getenv("RODIUMAI_API_KEY") or "").strip(),
        rodiumai_base_url=(os.getenv("RODIUMAI_BASE_URL") or DEFAULT_RODIUM_BASE_URL).strip(),
        stt_model=(os.getenv("STT_MODEL") or DEFAULT_STT_MODEL).strip(),
        summary_model=(os.getenv("SUMMARY_MODEL") or DEFAULT_SUMMARY_MODEL).strip(),
        max_audio_mb=_env_int("MAX_AUDIO_MB", 25),
        max_audio_seconds=_env_int("MAX_AUDIO_SECONDS", 600),
        demo_mode=_env_bool("DEMO_MODE", True),
    )


settings = load_settings()
