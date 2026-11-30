"""Reporting every container (not only the labelled ones) and the image of each; actions are not widened by it."""

from datetime import datetime, timezone

import httpx
import pytest
from collector.actions import ActionRefused, ContainerInfo, DockerApi, DockerCli, ShowAll, parse_inspect
from collector.services import ServiceReader, clean_image

NOW = datetime(2026, 11, 5, 12, 0, 0, tzinfo=timezone.utc)


def test_the_http_api_lists_every_container_not_only_the_labelled_ones():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(dict(request.url.params))
        return httpx.Response(200, json=[{"Names": ["/web"]}, {"Names": ["/db"]}, {"Names": ["/web"]}])

    api = DockerApi(client=httpx.Client(base_url="http://docker", transport=httpx.MockTransport(handler)))
    assert api.list_all() == ["web", "db"]
    assert seen == [{"all": "1"}]  # no label filter


def test_the_docker_program_lists_every_container():
    calls = []

    def runner(args, timeout):
        calls.append(args)
        return 0, "web\ndb\n\n"

    assert DockerCli(runner=runner, merged_runner=runner).list_all() == ["web", "db"]
    assert calls == [["docker", "ps", "-a", "--format", "{{.Names}}"]]


class Inner:
    def __init__(self):
        self.restarted = []

    def list_monitored(self):
        return ["labelled"]

    def list_all(self):
        return ["labelled", "other"]

    def inspect(self, name):
        return ContainerInfo(labels={}, running=True, restarting=False, health=None, name=name, started_at="2026-11-05T11:00:00Z", image="nginx:1.27")

    def restart(self, name):
        self.restarted.append(name)

    def logs(self, name, since, tail):
        return f"logs of {name}"


def test_show_all_lists_everything_reads_through_and_never_restarts():
    inner = Inner()
    shown = ShowAll(inner)
    assert shown.list_monitored() == ["labelled", "other"]
    assert shown.logs("other", NOW, 5) == "logs of other"
    with pytest.raises(ActionRefused):
        shown.restart("other")
    assert inner.restarted == []


def test_the_reader_reports_every_container_with_its_image_when_shown_all():
    class Pm2:
        def processes(self):
            return {}

    services = ServiceReader(ShowAll(Inner()), Pm2(), docker=True).read(NOW)
    assert [(s.name, s.image, s.state) for s in services] == [("labelled", "nginx:1.27", "running"), ("other", "nginx:1.27", "running")]


def test_the_image_is_read_from_docker_inspect():
    assert parse_inspect([{"Name": "/web", "Config": {"Image": "ghcr.io/acme/web:2.1", "Labels": {}}, "State": {"Running": True}}]).image == "ghcr.io/acme/web:2.1"
    assert parse_inspect([{"Name": "/web", "State": {}}]).image == ""


@pytest.mark.parametrize("image", ["nginx", "nginx:1.27", "ghcr.io/acme/web:2.1", "postgres@sha256:" + "a" * 64, "localhost:5000/app"])
def test_a_plain_image_name_is_sent(image):
    assert clean_image(image) == image


@pytest.mark.parametrize("image", ["", "   ", "user:secret@registry.example.com/app", "has space", "-rf", "a" * 130, "x;rm -rf /"])
def test_anything_else_is_not_sent(image):
    assert clean_image(image) is None
