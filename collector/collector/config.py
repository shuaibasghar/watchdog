from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# On a dev machine the repo-root .env is read. On a VPS the values normally come from real
# environment variables (they take priority over the file), so a missing file is fine.
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    """Collector settings. Deliberately has no Supabase keys: the collector only knows the
    API URL and its own per-site token, so a leak from a client VPS exposes nothing else."""

    model_config = SettingsConfigDict(env_file=ENV_FILE, env_file_encoding="utf-8", extra="ignore")

    # Where to send metrics (POST {api_url}/ingest).
    api_url: str = "http://127.0.0.1:8000"
    # Per-site secret. Required: without it the API would reject every request anyway.
    collector_token: str = Field(min_length=1)
    # The website being monitored.
    site_url: str = Field(min_length=1)
    # Seconds between samples.
    collect_interval_sec: int = Field(30, ge=1)
    # Filesystem whose usage is reported. In a container, mount the host path read-only and
    # point this at it, otherwise "/" is the container's own filesystem.
    disk_path: str = "/"

    @field_validator("api_url", "site_url")
    @classmethod
    def clean_url(cls, value: str) -> str:
        # Only web URLs: rejects file://, ftp:// and the like before anything is requested.
        if not value.startswith(("http://", "https://")):
            raise ValueError("must start with http:// or https://")
        return value.rstrip("/")


@lru_cache
def get_settings() -> Settings:
    return Settings()
