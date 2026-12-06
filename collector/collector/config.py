import re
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

    # ---- actions (restart a container or a PM2 process after the owner approved it)
    # On by default (full control): every action still runs only after the owner approved it. ALLOW_ACTIONS=false turns it off.
    allow_actions: bool = True
    # Seconds between asking the API for an approved action.
    command_poll_sec: float = Field(5, ge=1, le=300)
    # While the owner has paused this collector in the dashboard (to save database space), it only asks this often
    # whether it may start again. Under 120 s, so the "collector offline" alarm never opens after a resume.
    paused_check_sec: int = Field(60, ge=10, le=110)
    # How long to wait, after a restart, for the container or process and then the site to be back.
    action_verify_sec: float = Field(60, ge=5, le=600)
    # Redeploy and rollback run the owner's own commands, listed in a JSON file on THIS machine (see collector/deploy.py).
    # Empty: the collector refuses them. The API only sends a name; it can never send a command.
    deploy_config: str = ""
    # How long to wait, after a deploy command finished, for the container or process and then the site to be back.
    deploy_verify_sec: float = Field(180, ge=10, le=600)
    # Docker: an HTTP address (a docker-socket-proxy, ideally), else the local socket, else the `docker` program.
    docker_url: str = ""
    docker_socket: str = "/var/run/docker.sock"
    # PM2 processes that are always reported (kept from when it was also an allowlist; actions no longer need it).
    pm2_allowlist: str = ""

    # ---- reporting which containers and processes are running (names, state and uptime only)
    # Docker containers are reported when they carry the label watchdog.monitor=true (or watchdog.allow=true).
    # Turn this off on a server that has no Docker, so the collector does not try every 30 seconds.
    services_docker: bool = True
    # Look (as a normal user, changing nothing) at how many packages can be updated and whether a restart is waiting. Debian and Ubuntu.
    check_updates: bool = True
    # Read the website's own libraries from the lock files next to its code (package-lock.json, requirements.txt, Pipfile.lock, poetry.lock,
    # composer.lock) so WatchDog can say which versions have known security problems. The folders Docker Compose started the containers from
    # are found by themselves; list more here, separated by commas. Only the folder name, the library names and versions are sent.
    check_libraries: bool = True
    # Let the assistant READ the website's code and configuration (never secrets, never outside the project folders) when the owner has also
    # has not switched it off for the site in the dashboard. On by default; WD_CODE=0 in the install command turns it off.
    allow_code_read: bool = True
    # Let the assistant ask this server live, read-only questions (containers, one container's logs, stats, the web server's config, PM2,
    # services, open ports, package files...). Named reads only, secrets hidden, nothing is changed (see collector/probes.py). WD_LIVE=0 turns it off.
    allow_live_read: bool = True
    app_paths: str = ""
    # Report EVERY container on the server (name, image, state, uptime, error lines), not only the labelled ones.
    services_docker_all: bool = False
    # PM2 processes to report. The ones in PM2_ALLOWLIST are always reported as well.
    pm2_monitor: str = ""

    # ---- reading error lines (only failures are sent, cleaned of secrets first; see collector/logs.py)
    # Caddy's JSON access log (add `log { output file /var/log/caddy/access.log; format json }` to the site block).
    caddy_log_path: str = ""
    # When no path is given above, look for the access log in the usual places (see discover.py). A web server in a Docker container needs
    # no path: its log is read from the container.
    auto_find_logs: bool = True
    # Caddy runs as a system service and writes its access log to the system journal (no file): read it with journalctl. Needs the group
    # systemd-journal for the collector's user; the install command sets this up when it finds such a Caddy.
    caddy_journal: bool = False
    # Nginx: the access log in the default "combined" format, and the error log.
    nginx_access_log: str = ""
    nginx_error_log: str = ""
    # The error lines of the containers marked watchdog.monitor=true.
    logs_docker: bool = True

    @property
    def pm2_names(self) -> frozenset[str]:
        return frozenset(n.strip() for n in self.pm2_allowlist.split(",") if n.strip())

    @property
    def pm2_monitored(self) -> frozenset[str]:
        return self.pm2_names | frozenset(n.strip() for n in self.pm2_monitor.split(",") if n.strip())

    @field_validator("pm2_allowlist", "pm2_monitor")
    @classmethod
    def plain_process_names(cls, value: str) -> str:
        for name in (n.strip() for n in value.split(",") if n.strip()):
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", name):
                raise ValueError(f"{name!r} is not a plain process name (letters, digits, _ . -)")
        return value

    @field_validator("api_url", "site_url", "docker_url")
    @classmethod
    def clean_url(cls, value: str) -> str:
        # Only web URLs: rejects file://, ftp:// and the like before anything is requested.
        if value == "":
            return value  # docker_url may be left empty
        if not value.startswith(("http://", "https://")):
            raise ValueError("must start with http:// or https://")
        return value.rstrip("/")


@lru_cache
def get_settings() -> Settings:
    return Settings()
