"""The local compose file keeps the collector small and the Docker proxy narrow, and its paths agree with each other."""

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
COMPOSE = yaml.safe_load((ROOT / "infra" / "docker-compose.yml").read_text(encoding="utf-8"))
CADDYFILE = (ROOT / "infra" / "caddy" / "Caddyfile").read_text(encoding="utf-8")
SERVICES = COMPOSE["services"]


def env(name):
    value = SERVICES[name].get("environment", {})
    return value if isinstance(value, dict) else dict(item.split("=", 1) for item in value)


def test_the_collector_gets_only_its_own_settings_never_a_database_or_model_key():
    collector = SERVICES["collector"]
    assert "env_file" not in collector  # a whole .env would hand it the Supabase and OpenAI keys
    forbidden = ("SUPABASE", "OPENAI", "WHATSAPP", "DB_URL", "SERVICE_ROLE")
    assert [k for k in env("collector") if any(f in k for f in forbidden)] == []
    assert "COLLECTOR_TOKEN" in env("collector")


def test_only_the_api_gets_the_whole_env_file():
    assert [name for name, s in SERVICES.items() if "env_file" in s] == ["api"]


def test_actions_are_on_by_default_and_can_be_turned_off():
    assert env("collector")["ALLOW_ACTIONS"].endswith(":-true}")


def test_the_docker_proxy_allows_only_listing_logs_restarts_stops_and_starts():
    proxy = env("docker-proxy")
    assert str(proxy["CONTAINERS"]) == "1" and str(proxy["ALLOW_RESTARTS"]) == "1" and str(proxy["POST"]) == "0"
    assert str(proxy["ALLOW_STOP"]) == "1" and str(proxy["ALLOW_START"]) == "1"
    assert set(proxy) == {"CONTAINERS", "ALLOW_RESTARTS", "ALLOW_STOP", "ALLOW_START", "POST"}  # nothing else is opened: exec, images, volumes...
    assert "ports" not in SERVICES["docker-proxy"]  # not reachable from the host
    assert all(v.endswith(":ro") for v in SERVICES["docker-proxy"]["volumes"])


def test_only_the_collector_side_services_wait_for_the_collector_profile():
    assert SERVICES["collector"]["profiles"] == ["collector"] and SERVICES["docker-proxy"]["profiles"] == ["collector"]
    for name in ("site", "caddy", "api"):
        assert "profiles" not in SERVICES[name]


def test_the_collector_talks_to_the_other_services_by_name_not_through_the_host():
    e = env("collector")
    assert e["API_URL"] == "http://api:8000" and e["DOCKER_URL"] == "http://docker-proxy:2375" and e["SITE_URL"] == "http://caddy"
    assert "localhost" not in " ".join(e.values())


def test_the_log_path_matches_between_caddy_and_the_collector_and_is_read_only_there():
    path = env("collector")["CADDY_LOG_PATH"]
    assert f"output file {path}" in CADDYFILE
    assert "mode 644" in CADDYFILE  # the collector runs as another user
    mounts = [v for v in SERVICES["collector"]["volumes"] if v.startswith("caddy-logs:")]
    assert mounts and mounts[0].endswith(":ro") and path.startswith(mounts[0].split(":")[1])
    assert any(v.startswith("caddy-logs:") and not v.endswith(":ro") for v in SERVICES["caddy"]["volumes"])


def test_caddy_logs_json_and_proxies_the_demo_site_on_its_port():
    assert "format json" in CADDYFILE and "reverse_proxy site:8080" in CADDYFILE and "admin off" in CADDYFILE


def test_the_demo_site_is_labelled_for_monitoring_and_actions():
    labels = SERVICES["site"]["labels"]
    assert labels["watchdog.monitor"] == "true" and labels["watchdog.allow"] == "true"


@pytest.mark.parametrize("name", ["site", "caddy", "api", "docker-proxy", "collector"])
def test_every_service_restarts_unless_stopped(name):
    assert SERVICES[name]["restart"] == "unless-stopped"


def test_published_ports_are_the_three_documented_ones():
    published = {p for s in SERVICES.values() for p in s.get("ports", [])}
    assert published == {"8081:8080", "8082:80", "8000:8000"}


def test_the_images_are_pinned_to_a_tag_not_latest():
    for s in SERVICES.values():
        if "image" in s:
            assert ":" in s["image"] and not s["image"].endswith(":latest")


def test_the_api_image_is_built_without_dev_requirements():
    root = (ROOT / "apps" / "api")
    assert "pytest" not in (root / "requirements.txt").read_text(encoding="utf-8")
    assert "tests" in (root / ".dockerignore").read_text(encoding="utf-8")
    assert "USER " in (root / "Dockerfile").read_text(encoding="utf-8")
