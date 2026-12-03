from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# .env lives at the repo root, so it loads no matter where uvicorn is started from. In a container the code is at /app/app, which
# has no repo root above it: the settings come from the environment there, and a missing file is fine.
_PARENTS = Path(__file__).resolve().parents
ENV_FILE = (_PARENTS[3] if len(_PARENTS) > 3 else Path("/app")) / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, env_file_encoding="utf-8", extra="ignore")

    supabase_url: str = ""
    supabase_service_role_key: str = ""
    supabase_db_url: str = ""

    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    # Claude, for an account that picks Anthropic in the dashboard (the key is only ever read from here).
    anthropic_api_key: str = ""

    whatsapp_verify_token: str = ""
    whatsapp_access_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_app_secret: str = ""
    # The number people write to, in international form (+92...), only to show it and to build the wa.me link in the dashboard.
    whatsapp_business_number: str = ""
    whatsapp_api_version: str = "v21.0"

    # The one browser origin allowed to call the API (the dashboard). No trailing slash.
    web_origin: str = "http://localhost:3000"

    # Seconds between the looks at every verified site from the internet (see app/external_job.py). 0 switches them off.
    external_check_interval_sec: int = 300

    # Ask the public vulnerability database OSV about the website's libraries (names and versions only). false switches it off.
    osv_enabled: bool = True

    # Limits on assistant questions per account. 0 = no limit, the default for all three.
    # Model tokens per day (resets at midnight UTC); one deep question can use up to 250,000, so a limit, if set, should be well above that.
    agent_daily_tokens: int = 0
    agent_per_minute: int = 0  # questions started in one minute
    agent_concurrent: int = 0  # questions being answered at the same time

    # DEVELOPMENT ONLY: answer a request for a phone code with the code itself, because WhatsApp sending is not built yet.
    # Never set this on a server that real people use: anyone who can call the API could then verify any number.
    dev_show_phone_codes: bool = False

    collector_token: str = ""
    site_url: str = ""
    collect_interval_sec: int = 30


@lru_cache
def get_settings() -> Settings:
    return Settings()
