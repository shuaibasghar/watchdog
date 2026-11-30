"""What the collector finds out about the server: Docker or PM2, Caddy or Nginx, and what it could read but was not told to."""

import pytest
from collector import main as collector_main
from collector.actions import ActionFailed, Pm2Process
from collector.detect import MAX_HINTS, REPORT_EVERY_SEC, EnvironmentReporter, Probe, detect
from collector.sender import build_payload

from tests.test_logs import CHECK, METRICS, NOW, RecordingSender


class Containers:
    def __init__(self, names=("web",), error=None):
        self.names, self.error = list(names), error

    def list_monitored(self):
        if self.error:
            raise self.error
        return self.names


class Pm2Fake:
    def __init__(self, processes=None, error=None):
        self.found, self.error = processes or {}, error

    def processes(self):
        if self.error:
            raise self.error
        return {name: Pm2Process("online") for name in self.found}


def files(*present):
    return lambda path: path in present


CADDY, NGINX = "/var/log/caddy/access.log", "/var/log/nginx/access.log"


def look(containers=None, pm2=None, exists=files(), **probe):
    return detect(containers, pm2, Probe(**probe), exists)


def test_docker_with_a_labelled_container_and_a_configured_caddy_log_is_found_without_hints():
    d = look(Containers(["web", "worker"]), Pm2Fake(error=ActionFailed("no pm2")), exists=files("/srv/caddy.log"), caddy_log_path="/srv/caddy.log", pm2_monitor_set=False)
    assert d == {"docker": True, "pm2": False, "monitored_containers": 2, "pm2_processes": 0, "proxy": "caddy", "hints": []}


def test_pm2_with_processes_is_found_and_nginx_by_its_configured_log():
    d = look(None, Pm2Fake({"api": 1, "worker": 1}), exists=files("/srv/n.log"), nginx_access_log="/srv/n.log", pm2_monitor_set=True)
    assert (d["docker"], d["pm2"], d["pm2_processes"], d["proxy"], d["hints"]) == (False, True, 2, "nginx", [])


def test_nothing_found_is_said_plainly_not_guessed():
    d = look(Containers([], error=OSError("no socket")), Pm2Fake(error=ActionFailed("no pm2")))
    assert d == {"docker": False, "pm2": False, "monitored_containers": 0, "pm2_processes": 0, "proxy": "none", "hints": []}


@pytest.mark.parametrize("error", [ActionFailed("x"), OSError("x"), RuntimeError("odd"), ValueError("v")])
def test_a_docker_or_pm2_that_fails_in_any_way_is_just_not_found(error):
    d = look(Containers(error=error), Pm2Fake(error=error))
    assert d["docker"] is False and d["pm2"] is False


def test_docker_without_a_labelled_container_gets_a_hint_about_the_label():
    d = look(Containers([]), None)
    assert d["docker"] is True and d["monitored_containers"] == 0 and "watchdog.monitor=true" in d["hints"][0]


def test_pm2_with_processes_but_nothing_to_report_gets_a_hint_and_without_processes_it_does_not():
    assert "PM2_MONITOR" in look(None, Pm2Fake({"api": 1}), pm2_monitor_set=False)["hints"][0]
    assert look(None, Pm2Fake({"api": 1}), pm2_monitor_set=True)["hints"] == []
    assert look(None, Pm2Fake({}), pm2_monitor_set=False)["hints"] == []


def test_a_log_at_the_usual_place_with_no_path_set_is_a_hint_and_names_the_setting():
    d = look(exists=files(CADDY))
    assert d["proxy"] == "caddy" and d["hints"] == ["A Caddy access log exists at the usual place, but CADDY_LOG_PATH is not set, so no request counts are read."]
    d = look(exists=files(NGINX))
    assert d["proxy"] == "nginx" and "NGINX_ACCESS_LOG" in d["hints"][0]


def test_two_web_servers_at_the_usual_places_is_unknown_with_both_hints():
    d = look(exists=files(CADDY, NGINX))
    assert d["proxy"] == "unknown" and len(d["hints"]) == 2


def test_a_configured_log_wins_over_the_usual_place_and_is_not_hinted_about():
    d = look(exists=files("/srv/n.log", CADDY), nginx_access_log="/srv/n.log")
    assert d["proxy"] == "nginx" and d["hints"] == []


def test_an_unset_path_is_never_taken_for_a_log_even_when_every_file_seems_to_exist():
    everything = lambda path: True  # noqa: E731
    d = look(exists=everything)
    assert d["proxy"] == "unknown" and len(d["hints"]) == 2  # both usual places, found as usual places, not as configured logs
    d = look(exists=everything, caddy_log_path="/srv/c.log")
    assert d["proxy"] == "caddy" and all("CADDY_LOG_PATH" not in h for h in d["hints"])


def test_a_path_that_is_set_but_has_no_file_is_a_hint_not_a_proxy():
    d = look(exists=files(), caddy_log_path="/srv/missing.log")
    assert d["proxy"] == "none" and d["hints"] == ["CADDY_LOG_PATH is set, but there is no file there (yet)."]


def test_no_path_from_the_server_is_ever_sent():
    d = look(Containers(["web"]), None, exists=files("/srv/secret-site/caddy.log"), caddy_log_path="/srv/secret-site/caddy.log")
    assert "secret-site" not in str(d)
    d = look(exists=files(), caddy_log_path="/srv/secret-site/missing.log")
    assert "secret-site" not in str(d)


def test_there_are_never_more_than_a_few_hints():
    assert len(look(Containers([]), Pm2Fake({"a": 1}), exists=files(CADDY, NGINX), nginx_access_log="/x", caddy_log_path="/y")["hints"]) <= MAX_HINTS


def test_with_docker_turned_off_in_the_settings_it_is_not_even_asked():
    asked = []

    class Spy(Containers):
        def list_monitored(self):
            asked.append(1)
            return ["web"]

    assert look(Spy(), None, services_docker=False)["docker"] is False and asked == []
    assert look(Spy(), None, services_docker=True)["docker"] is True and asked == [1]


# ---- how often it is reported

def reporter(results):
    it = iter(results)
    t = [0.0]
    return EnvironmentReporter(lambda: next(it), lambda: t[0]), t


def test_it_is_reported_on_the_first_cycle_and_then_only_every_six_hours():
    r, t = reporter([{"n": 1}, {"n": 2}, {"n": 3}])
    assert r.read() == {"n": 1} and r.read() is None
    t[0] = REPORT_EVERY_SEC - 1
    assert r.read() is None
    t[0] = REPORT_EVERY_SEC
    assert r.read() == {"n": 2} and r.read() is None


def test_a_failure_while_looking_is_nothing_to_report_and_is_tried_again_in_six_hours():
    def boom():
        raise RuntimeError("odd")

    t = [0.0]
    r = EnvironmentReporter(boom, lambda: t[0])
    assert r.read() is None and r.read() is None


# ---- in the sample

def test_the_payload_has_it_only_when_there_is_something():
    assert "environment" not in build_payload(NOW, METRICS, CHECK)
    assert "environment" not in build_payload(NOW, METRICS, CHECK, None, None, None, None, None)
    assert build_payload(NOW, METRICS, CHECK, None, None, None, None, {"docker": True})["environment"] == {"docker": True}


def test_a_cycle_sends_it_once_and_a_broken_reporter_never_costs_the_sample(monkeypatch):
    class Settings:
        disk_path, site_url = "/", "https://shop.example"

    monkeypatch.setattr(collector_main, "collect_system_metrics", lambda path: METRICS)
    monkeypatch.setattr(collector_main, "check_site", lambda url: CHECK)
    r, _ = reporter([{"docker": True, "pm2": False, "proxy": "caddy"}])
    sender = RecordingSender()
    collector_main.collect_and_send(Settings(), sender, None, None, None, r)
    collector_main.collect_and_send(Settings(), sender, None, None, None, r)
    assert sender.payloads[0]["environment"]["proxy"] == "caddy" and "environment" not in sender.payloads[1]
    assert sender.payloads[1]["cpu_percent"] == METRICS.cpu_percent


# ---- a web server in a container, or installed without a log

class WithImages(Containers):
    def __init__(self, images, error=None):
        super().__init__(list(images), error)
        self.images = images

    def inspect(self, name):
        from collector.actions import ContainerInfo

        return ContainerInfo(labels={}, running=True, restarting=False, health=None, name=name, image=self.images[name])


def test_caddy_in_a_container_is_found_by_its_image_even_with_no_log_file():
    d = look(WithImages({"proxy": "caddy:2-alpine", "app": "acme/app:1"}), Pm2Fake(error=ActionFailed("no pm2")))
    assert d["proxy"] == "caddy" and d["docker"] is True
    assert any("Caddy runs in the container proxy" in h and "log` to the site block" in h for h in d["hints"])


def test_a_web_server_container_is_found_by_its_name_when_the_image_is_not_telling():
    d = look(WithImages({"staging-nginx-1": "registry.local/web:7"}), Pm2Fake(error=ActionFailed("no pm2")))
    assert d["proxy"] == "nginx"


def test_two_kinds_of_web_server_are_said_to_be_there_but_none_is_named_as_the_one():
    d = look(WithImages({"caddy": "caddy:2", "staging-nginx-1": "nginx:1.27"}), Pm2Fake(error=ActionFailed("no pm2")))
    assert d["proxy"] == "unknown" and len([h for h in d["hints"] if "runs in the container" in h]) == 2


def test_caddy_installed_on_the_server_without_an_access_log_is_found_by_its_config_and_told_how_to_turn_the_log_on():
    d = look(None, Pm2Fake(error=ActionFailed("no pm2")), exists=files("/etc/caddy/Caddyfile"))
    assert d["proxy"] == "caddy" and any("writes no access log" in h and "output file /var/log/caddy/access.log" in h for h in d["hints"])
    n = look(None, Pm2Fake(error=ActionFailed("no pm2")), exists=files("/etc/nginx/nginx.conf"))
    assert n["proxy"] == "nginx" and any("NGINX_ACCESS_LOG" in h for h in n["hints"])


def test_a_real_log_file_still_wins_over_a_container():
    d = look(WithImages({"proxy": "caddy:2"}), None, exists=files("/srv/n.log"), nginx_access_log="/srv/n.log")
    assert d["proxy"] == "nginx"


def test_nothing_that_looks_like_a_web_server_stays_none():
    d = look(WithImages({"app": "acme/app:1", "db": "postgres:16"}), None)
    assert d["proxy"] == "none" and d["hints"] == [h for h in d["hints"] if "runs in the container" not in h]
