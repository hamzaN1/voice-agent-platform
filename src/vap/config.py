"""Runtime settings, read from environment variables / .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Providers
    llm_provider: str = "anthropic"
    llm_model: str = ""
    stt_provider: str = "deepgram"
    stt_model: str = "nova-3"
    tts_provider: str = "deepgram"
    tts_voice: str = "aura-2-thalia-en"

    anthropic_api_key: str = ""
    openrouter_api_key: str = ""
    gemini_api_key: str = ""
    openai_api_key: str = ""
    xai_api_key: str = ""
    deepgram_api_key: str = ""

    # Audio: rate the pipeline runs at for input. 8000 = native telephony audio.
    pipeline_in_sample_rate: int = 8000

    # Agent networking
    agent_bind: str = "127.0.0.1"
    agent_audiosocket_port: int = 9093
    agent_http_port: int = 8701

    # Asterisk ARI (originate for evals; transfer status)
    ari_host: str = "127.0.0.1"
    ari_port: int = 8188
    ari_user: str = "vap"
    ari_password: str = "change-me-ari"

    # Business
    clinic_timezone: str = "America/New_York"
    # ISO date to pin "today" (deterministic evals). Empty = real date.
    fake_today: str = ""
    reception_extension: str = "6002"

    # Storage
    vap_data_dir: Path = Path("data")
    # Postgres: owner role (migrations, cross-tenant system tasks) and the
    # RLS-restricted app role used for all tenant work.
    database_url: str = "postgresql+asyncpg://vap:vap@127.0.0.1:5442/vap"
    app_database_url: str = "postgresql+asyncpg://vap_app:vap_app@127.0.0.1:5442/vap"
    redis_url: str = "redis://127.0.0.1:6389/0"
    qdrant_url: str = "http://127.0.0.1:6343"

    # Web / API
    api_bind: str = "127.0.0.1"
    api_port: int = 8700
    public_url: str = "http://localhost:3070"
    cookie_secure: bool = False
    session_ttl_days: int = 14
    # Sign-ups allowed per client IP per hour (raise for automated tests).
    signup_limit_per_hour: int = 10
    # HMAC secret for browser test-call tokens (API -> voice runtime).
    voice_token_secret: str = "dev-voice-token-secret-change-me"
    # Fernet key for workspace secrets at rest (webhook secrets, trunk passwords).
    secrets_key: str = ""
    # Development only: let webhooks target plain http (still public addresses only).
    allow_http_webhooks: bool = False
    # Development only: allow SIP trunks on private addresses (a lab PBX).
    allow_private_trunks: bool = False

    # Knowledge
    # fastembed = local BAAI/bge-small-en-v1.5 (CPU, no key); hash = lexical, for tests.
    embedder: str = "fastembed"
    qdrant_collection: str = "knowledge"
    crawl_max_pages: int = 30
    crawl_max_depth: int = 3
    crawl_limit_per_hour: int = 10
    # Model for offline analysis: profile extraction, call summaries, simulated callers.
    analysis_model: str = "claude-opus-5-5"

    # Background jobs: arq (worker process) | inline (task in the API process) |
    # sync (awaited in the request; tests).
    jobs_mode: str = "arq"

    @property
    def db_path(self) -> Path:
        return self.vap_data_dir / "vap.db"

    @property
    def recordings_dir(self) -> Path:
        return self.vap_data_dir / "recordings"

    @property
    def models_dir(self) -> Path:
        return self.vap_data_dir / "models"


@lru_cache
def get_settings() -> Settings:
    return Settings()
