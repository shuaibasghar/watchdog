"""Finding the access log by itself, and counting a web server container's traffic from its output (no log path needed)."""

import os
from datetime import datetime, timedelta, timezone

from collector.actions import ContainerInfo
from collector.discover import find_access_logs
from collector.logs import LogReader

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)


# ---- looking in the usual places

def fake_disk(files):
    """exists() and glob() over a made-up list of files (all of them readable)."""
    import fnmatch

    return (lambda p: p in files), (lambda pattern: [f for f in files if fnmatch.fnmatch(f, pattern)])


def test_the_usual_places_are_tried_and_what_is_set_by_hand_is_not_needed(monkeypatch):
    monkeypatch.setattr(os, "access", lambda path, mode: True)
    exists, expand = fake_disk({"/var/log/nginx/access.log", "/var/log/nginx/error.log"})
    found = find_access_logs(exists, expand)
    assert found == {"caddy": "", "nginx_access": "/var/log/nginx/access.log", "nginx_error": "/var/log/nginx/error.log"}


def test_a_log_with_another_name_is_found_by_its_pattern_but_the_error_log_is_never_taken_for_an_access_log(monkeypatch):
    monkeypatch.setattr(os, "access", lambda path, mode: True)
    exists, expand = fake_disk({"/var/log/nginx/mysite.access.log", "/var/log/nginx/error.log"})
    assert find_access_logs(exists, expand)["nginx_access"] == "/var/log/nginx/mysite.access.log"
    only_error = fake_disk({"/var/log/nginx/error.log"})
    assert find_access_logs(*only_error)["nginx_access"] == ""


def test_a_log_this_user_cannot_read_is_not_used(monkeypatch):
    monkeypatch.setattr(os, "access", lambda path, mode: False)
    assert find_access_logs(*fake_disk({"/var/log/caddy/access.log"})) == {"caddy": "", "nginx_access": "", "nginx_error": ""}


def test_nothing_found_is_fine():
    assert find_access_logs(*fake_disk(set())) == {"caddy": "", "nginx_access": "", "nginx_error": ""}


# ---- a web server in a container

def access(path, status=200, when="30/Nov/2026:12:00:10 +0000"):
    return f'203.0.113.9 - - [{when}] "GET {path} HTTP/1.1" {status} 512 "-" "Mozilla/5.0"'


class Docker:
    """Two containers: an nginx one (its access log is its output) and an app one."""

    def __init__(self, nginx_text="", app_text=""):
        self.texts = {"staging-nginx-1": nginx_text, "staging-app-1": app_text}

    def list_monitored(self):
        return list(self.texts)

    def inspect(self, name):
        image = "nginx:1.27" if "nginx" in name else "acme/app:1"
        return ContainerInfo(labels={}, running=True, restarting=False, health=None, name=name, image=image)

    def logs(self, name, since, tail):
        return self.texts[name]

    def restart(self, name):
        raise AssertionError("never")


def stamp(line, seconds=0):
    return f"{(NOW + timedelta(seconds=seconds)).strftime('%Y-%m-%dT%H:%M:%S')}.000000000Z {line}"


def reader(docker):
    moments = iter([NOW, NOW + timedelta(seconds=30), NOW + timedelta(seconds=60)])
    return LogReader(containers=docker, docker=True, clock=lambda: next(moments))


def test_a_nginx_container_gives_request_counts_without_any_log_path():
    docker = Docker()
    r = reader(docker)
    r.read()  # the first cycle only starts the clock
    docker.texts["staging-nginx-1"] = "\n".join(stamp(access(p)) for p in ["/api/poll"] * 30 + ["/", "/about"]) + "\n" + stamp(access("/missing", 404)) + "\n"
    lines = r.read()
    assert {k: v for k, v in r.traffic.items() if k != "endpoints"} == {"requests": 33, "seconds": 30, "top_path": "/api/poll", "top_path_requests": 30}
    assert r.traffic["endpoints"][0]["path"] == "/api/poll" and r.traffic["endpoints"][0]["requests"] == 30
    # The failed request is still an error line, with the container it came from.
    assert any(l["container_name"] == "staging-nginx-1" and l["http_status"] == 404 and l["path"] == "/missing" for l in lines)


def test_the_app_container_is_not_counted_as_a_web_server_but_its_errors_still_are_read():
    docker = Docker(app_text="")
    del docker.texts["staging-nginx-1"]  # no web server container at all: nothing to count the visits from
    r = reader(docker)
    r.read()
    docker.texts["staging-app-1"] = stamp("ERROR connection to database failed") + "\n"
    lines = r.read()
    assert r.traffic is None
    assert [l["container_name"] for l in lines] == ["staging-app-1"]


def test_the_file_and_the_container_are_never_added_up_the_busier_one_counts(tmp_path):
    path = tmp_path / "access.log"
    path.write_text("", encoding="utf-8")
    docker = Docker()
    moments = iter([NOW, NOW + timedelta(seconds=30), NOW + timedelta(seconds=60)])
    r = LogReader(nginx_access=str(path), containers=docker, docker=True, clock=lambda: next(moments))
    r.read()
    path.write_text(access("/from-file") + "\n", encoding="utf-8")
    docker.texts["staging-nginx-1"] = "\n".join(stamp(access("/from-container")) for _ in range(9)) + "\n"
    r.read()
    # A host file with a trickle (a health check) and the nginx container that answers the real site: the container counts,
    # and the two are never added up (when both log the same visits, adding would count each twice).
    assert r.traffic["requests"] == 9 and r.traffic["top_path"] == "/from-container"
    # Next cycle the file is the busier one (both write the same 20 visits, the container only shows 1 of them): 20, not 21.
    with open(path, "a", encoding="utf-8") as f:
        f.write("".join(access("/from-file") + "\n" for _ in range(20)))
    docker.texts["staging-nginx-1"] = stamp(access("/from-container")) + "\n"
    r.read()
    assert r.traffic["requests"] == 20 and r.traffic["top_path"] == "/from-file"



def test_a_secret_in_a_requested_path_does_not_leave_the_machine():
    docker = Docker()
    r = reader(docker)
    r.read()
    docker.texts["staging-nginx-1"] = stamp(access("/login?token=SECRETVALUE1234567890", 500)) + "\n"
    lines = r.read()
    assert "SECRETVALUE1234567890" not in str(lines) and "SECRETVALUE1234567890" not in str(r.traffic)
