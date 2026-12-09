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

    @property
    def db_path(self) -> Path:
        return self.vap_data_dir / "vap.db"

    @property
    def recordings_dir(self) -> Path:
        return self.vap_data_dir / "recordings"


@lru_cache
def get_settings() -> Settings:
    return Settings()
