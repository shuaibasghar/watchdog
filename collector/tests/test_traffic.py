"""Counting requests from the access log: the successful ones are counted, never sent."""

import json
from datetime import timedelta

import pytest
from collector.logs import MAX_COUNTED_PATHS, LogReader, request_path
from collector.sender import build_payload

from collector import main as collector_main
from tests.test_logs import ACCESS, CHECK, METRICS, NOW, RecordingSender, caddy, clock, write


def reader_for(tmp_path, *, nginx=False, moments=2):
    path = tmp_path / ("nginx.log" if nginx else "caddy.log")
    write(path, "", "w")
    kwargs = {"nginx_access": str(path)} if nginx else {"caddy": str(path)}
    return LogReader(**kwargs, clock=clock(*[NOW + timedelta(seconds=30 * i) for i in range(moments)])), path


def hit(uri, status=200):
    return caddy(request={"remote_ip": "203.0.113.7", "method": "GET", "host": "x.example", "uri": uri}, status=status)


def test_the_first_cycle_has_no_traffic_because_its_window_is_unknown(tmp_path):
    reader, path = reader_for(tmp_path)
    write(path, hit("/a") + "\n")
    reader.read()
    assert reader.traffic is None


def test_successful_requests_are_counted_with_the_busiest_path(tmp_path):
    reader, path = reader_for(tmp_path)
    reader.read()
    write(path, "".join(hit("/api/poll") + "\n" for _ in range(40)) + hit("/") + "\n" + hit("/x", 404) + "\n")
    reader.read()
    traffic = dict(reader.traffic)
    endpoints = traffic.pop("endpoints")
    assert traffic == {"requests": 42, "seconds": 30, "top_path": "/api/poll", "top_path_requests": 40}
    assert endpoints[0] == {"method": "GET", "path": "/api/poll", "requests": 40, "client_errors": 0, "server_errors": 0, "ok": 40}
    assert {"method": "GET", "path": "/x", "requests": 1, "client_errors": 1, "server_errors": 0, "ok": 0} in endpoints


def test_endpoints_keep_the_method_the_answers_and_a_rare_sign_up_among_busy_paths(tmp_path):
    reader, path = reader_for(tmp_path)
    reader.read()
    lines = "".join(hit(f"/page{i}") + "\n" for i in range(30) for _ in range(5))
    post = caddy(request={"remote_ip": "203.0.113.7", "method": "POST", "host": "x.example", "uri": "/api/signup?email=a@b.com"}, status=201) + "\n"
    write(path, lines + post)
    reader.read()
    found = {(e["method"], e["path"]): e for e in reader.traffic["endpoints"]}
    assert ("POST", "/api/signup") in found and found[("POST", "/api/signup")]["ok"] == 1
    assert len(reader.traffic["endpoints"]) <= 20 and "a@b.com" not in json.dumps(reader.traffic)


def test_the_query_string_is_never_part_of_the_top_path(tmp_path):
    reader, path = reader_for(tmp_path)
    reader.read()
    write(path, "".join(hit(f"/poll?token=secret{i}abcdef&u=me@x.com") + "\n" for i in range(5)))
    reader.read()
    assert reader.traffic["top_path"] == "/poll" and reader.traffic["top_path_requests"] == 5
    assert "secret" not in json.dumps(reader.traffic)


def test_a_secret_inside_the_path_is_redacted(tmp_path):
    reader, path = reader_for(tmp_path)
    reader.read()
    write(path, hit("/reset/Bearer-abcdefghijklmnopqrstuvwxyz0123456789") + "\n")
    reader.read()
    assert "abcdefghijklmnopqrstuvwxyz0123456789" not in json.dumps(reader.traffic)


def test_no_requests_in_a_cycle_is_zero_not_missing(tmp_path):
    reader, _ = reader_for(tmp_path)
    reader.read()
    reader.read()
    assert reader.traffic == {"requests": 0, "seconds": 30, "top_path": None, "top_path_requests": 0, "endpoints": []}


def test_lines_that_are_not_requests_are_not_counted(tmp_path):
    reader, path = reader_for(tmp_path)
    reader.read()
    write(path, json.dumps({"level": "info", "msg": "server running"}) + "\nnot json\n[1,2]\n" + hit("/a") + "\n")
    reader.read()
    assert reader.traffic["requests"] == 1


def test_nginx_access_lines_are_counted_too(tmp_path):
    reader, path = reader_for(tmp_path, nginx=True)
    reader.read()
    write(path, ACCESS + "\n" + ACCESS + "\n")
    reader.read()
    assert reader.traffic["requests"] == 2 and reader.traffic["seconds"] == 30


def test_without_an_access_log_there_is_no_traffic(tmp_path):
    reader = LogReader(nginx_error=str(tmp_path / "e.log"), clock=clock(NOW, NOW + timedelta(seconds=30)))
    reader.read()
    reader.read()
    assert reader.traffic is None


def test_a_scan_with_random_paths_cannot_grow_memory_and_still_counts_every_request(tmp_path):
    reader, path = reader_for(tmp_path)
    reader.read()
    n = MAX_COUNTED_PATHS + 200
    write(path, "".join(hit(f"/p{i}") + "\n" for i in range(n)) + "".join(hit("/late") + "\n" for _ in range(3)))
    reader.read()
    assert reader.traffic["requests"] == n + 3
    assert reader.traffic["top_path"] is not None and reader.traffic["top_path_requests"] >= 1


def test_the_window_is_the_time_since_the_previous_read(tmp_path):
    path = tmp_path / "c.log"
    write(path, "", "w")
    reader = LogReader(caddy=str(path), clock=clock(NOW, NOW + timedelta(seconds=95)))
    reader.read()
    write(path, hit("/a") + "\n")
    reader.read()
    assert reader.traffic["seconds"] == 95


@pytest.mark.parametrize("raw", ["", "{", "null", "[]", json.dumps({"request": "x"}), json.dumps({"request": {"uri": 5}}), json.dumps({"request": {}})])
def test_odd_caddy_lines_are_not_requests(raw):
    assert request_path(raw, "caddy") is None


def test_the_payload_carries_traffic_only_when_there_is_some():
    assert "traffic" not in build_payload(NOW, METRICS, CHECK)
    assert "traffic" not in build_payload(NOW, METRICS, CHECK, None, None, None)
    t = {"requests": 3, "seconds": 30, "top_path": "/a", "top_path_requests": 2}
    assert build_payload(NOW, METRICS, CHECK, None, None, t)["traffic"] == t


def test_a_cycle_sends_the_traffic_with_the_sample(monkeypatch):
    class Settings:
        disk_path, site_url = "/", "https://shop.example"

    monkeypatch.setattr(collector_main, "collect_system_metrics", lambda path: METRICS)
    monkeypatch.setattr(collector_main, "check_site", lambda url: CHECK)
    t = {"requests": 3, "seconds": 30, "top_path": "/a", "top_path_requests": 2}

    class Reader:
        enabled, traffic = True, t

        def read(self):
            return []

    sender = RecordingSender()
    collector_main.collect_and_send(Settings(), sender, None, Reader())
    assert sender.payloads[0]["traffic"] == t and "logs" not in sender.payloads[0]


def test_old_traffic_is_not_sent_when_reading_the_logs_failed(monkeypatch):
    class Settings:
        disk_path, site_url = "/", "https://shop.example"

    monkeypatch.setattr(collector_main, "collect_system_metrics", lambda path: METRICS)
    monkeypatch.setattr(collector_main, "check_site", lambda url: CHECK)

    class Broken:
        enabled, traffic = True, {"requests": 9, "seconds": 30, "top_path": "/a", "top_path_requests": 9}

        def read(self):
            raise RuntimeError("boom")

    sender = RecordingSender()
    collector_main.collect_and_send(Settings(), sender, None, Broken())
    assert "traffic" not in sender.payloads[0]


def test_the_certificate_days_are_in_the_payload_only_when_known():
    assert "ssl_days_left" not in build_payload(NOW, METRICS, CHECK)
    assert build_payload(NOW, METRICS, CHECK, None, None, None, 0)["ssl_days_left"] == 0  # zero days is a value
    assert build_payload(NOW, METRICS, CHECK, None, None, None, -1)["ssl_days_left"] == -1


def test_a_cycle_sends_the_certificate_days_and_survives_a_broken_check(monkeypatch):
    class Settings:
        disk_path, site_url = "/", "https://shop.example"

    monkeypatch.setattr(collector_main, "collect_system_metrics", lambda path: METRICS)
    monkeypatch.setattr(collector_main, "check_site", lambda url: CHECK)

    class Certs:
        def read(self):
            return 21

    class Broken:
        def read(self):
            raise RuntimeError("boom")

    sender = RecordingSender()
    collector_main.collect_and_send(Settings(), sender, None, None, Certs())
    collector_main.collect_and_send(Settings(), sender, None, None, Broken())
    assert sender.payloads[0]["ssl_days_left"] == 21 and "ssl_days_left" not in sender.payloads[1]
    assert sender.payloads[1]["cpu_percent"] == METRICS.cpu_percent
