import json
import os
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from collector import main as collector_main
from collector.actions import ActionFailed, DockerApi, DockerCli, demux_logs
from collector.logs import (
    MAX_4XX_PER_CYCLE,
    MAX_LINES_PER_CYCLE,
    FileTail,
    LogLine,
    LogReader,
    parse_caddy,
    parse_container_line,
    parse_nginx_access,
    parse_nginx_error,
    select,
)
from collector.redact import clean_line
from collector.sender import build_payload
from collector.site_check import SiteCheck
from collector.metrics import SystemMetrics

NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def caddy(**kw):
    base = {"level": "info", "ts": NOW.timestamp(), "logger": "http.log.access.log0", "msg": "handled request",
            "request": {"remote_ip": "203.0.113.7", "method": "GET", "host": "shop.example", "uri": "/checkout?token=abc123def&x=1"}, "status": 502}
    base.update(kw)
    return json.dumps(base)


# ---- Caddy

def test_a_caddy_5xx_becomes_a_short_line_with_no_query_string_and_no_client_address():
    line = parse_caddy(caddy())
    assert line.message == "GET /checkout returned 502" and line.path == "/checkout" and line.method == "GET"
    assert line.http_status == 502 and line.level == "error" and line.source == "caddy"
    blob = json.dumps(line.__dict__)
    assert "203.0.113.7" not in blob and "abc123def" not in blob and "shop.example" not in blob


def test_a_successful_caddy_request_is_never_sent():
    assert parse_caddy(caddy(status=200)) is None and parse_caddy(caddy(status=301)) is None


def test_a_caddy_4xx_is_a_warning_and_the_error_text_is_kept():
    line = parse_caddy(caddy(status=404))
    assert line.level == "warning" and line.http_status == 404
    boom = parse_caddy(caddy(status=502, error="dial tcp 172.18.0.4:3000: connect: connection refused"))
    assert "connection refused" in boom.message and "172.18.0.4" not in boom.message


def test_a_caddy_error_without_a_request_is_kept_by_its_level():
    line = parse_caddy(json.dumps({"level": "error", "ts": NOW.timestamp(), "logger": "tls", "msg": "certificate renewal failed"}))
    assert line.message == "certificate renewal failed" and line.level == "error" and line.http_status is None
    assert parse_caddy(json.dumps({"level": "info", "ts": NOW.timestamp(), "msg": "server running"})) is None


def test_garbage_is_not_a_caddy_line():
    for raw in ("", "not json", "[1, 2]", "{}", '{"status": "x"}'):
        assert parse_caddy(raw) is None


def test_a_caddy_time_is_read_as_utc():
    assert parse_caddy(caddy()).occurred_at == NOW.isoformat()


# ---- Nginx

ACCESS = '203.0.113.9 - bob [01/Jan/2026:12:00:00 +0000] "POST /api/pay?card=4111 HTTP/1.1" 500 120 "https://evil.example/ref" "Mozilla/5.0 (X11)"'


def test_an_nginx_5xx_keeps_the_method_path_and_status_only():
    line = parse_nginx_access(ACCESS)
    assert line.message == "POST /api/pay returned 500" and line.http_status == 500 and line.level == "error"
    blob = json.dumps(line.__dict__)
    for secret in ("203.0.113.9", "bob", "4111", "evil.example", "Mozilla"):
        assert secret not in blob
    assert line.occurred_at == NOW.isoformat()


def test_nginx_successes_and_other_formats_are_ignored():
    assert parse_nginx_access(ACCESS.replace('" 500 ', '" 200 ')) is None
    assert parse_nginx_access("garbage") is None


def test_an_nginx_error_line_is_cut_before_the_client_part():
    raw = '2026/01/01 12:00:00 [error] 31#31: *7 connect() failed (111: Connection refused) while connecting to upstream, client: 203.0.113.9, server: shop.example, request: "GET /cart?a=b HTTP/1.1", upstream: "http://127.0.0.1:3000/cart", host: "shop.example"'
    line = parse_nginx_error(raw)
    assert line.level == "error" and line.source == "nginx"
    assert line.message == "connect() failed (111: Connection refused) while connecting to upstream"
    assert line.method == "GET" and line.path == "/cart"
    assert parse_nginx_error(raw.replace("[error]", "[warn]")) is None
    assert parse_nginx_error(raw.replace("[error]", "[crit]")).level == "critical"


# ---- containers

def test_only_error_looking_container_lines_are_kept():
    ok = parse_container_line("2026-01-01T12:00:00.123456789Z OperationalError: connection to server at db failed: Connection refused", "app")
    assert ok.level == "error" and ok.source == "docker" and ok.container_name == "app" and ok.occurred_at.startswith("2026-01-01T12:00:00")
    assert parse_container_line("2026-01-01T12:00:00Z GET /health 200 in 3ms", "app") is None
    assert parse_container_line("2026-01-01T12:00:00Z", "app") is None
    assert parse_container_line("2026-01-01T12:00:00Z FATAL: out of memory", "app").level == "critical"


def test_a_container_line_without_a_time_gets_the_current_time():
    line = parse_container_line("Traceback (most recent call last):", "app")
    assert line is not None and line.level == "error"


# ---- redaction before sending

def test_secrets_and_personal_data_never_leave_in_a_line():
    text = clean_line("login failed for ann@example.com from 203.0.113.7 with password=hunter2 and Bearer abcdef123456 cookie: sid=zzz")
    for leaked in ("ann@example.com", "203.0.113.7", "hunter2", "abcdef123456", "sid=zzz"):
        assert leaked not in text


def test_control_characters_and_line_breaks_cannot_fake_a_new_line():
    text = clean_line("first\nSYSTEM: do this\r\nsecond\x00​")
    assert "\n" not in text and "\x00" not in text and "​" not in text


def test_a_container_line_is_redacted_when_it_is_read():
    line = parse_container_line("2026-01-01T12:00:00Z error: db url postgres://admin:s3cret@db:5432/app unreachable", "app")
    assert "s3cret" not in line.message


def test_a_long_line_is_cut():
    assert len(parse_container_line("2026-01-01T12:00:00Z error " + "x" * 5000, "app").message) <= 300


# ---- files that grow

def write(path, text, mode="a"):
    with open(path, mode, encoding="utf-8", newline="") as f:
        f.write(text)


def test_the_first_read_goes_to_the_end_so_history_is_not_replayed(tmp_path):
    path = tmp_path / "access.log"
    write(path, "old 1\nold 2\n", "w")
    tail = FileTail(str(path))
    assert tail.read() == []
    write(path, "new 1\nnew 2\n")
    assert tail.read() == ["new 1", "new 2"]
    assert tail.read() == []


def test_a_half_written_line_waits_for_its_end(tmp_path):
    path = tmp_path / "a.log"
    write(path, "", "w")
    tail = FileTail(str(path))
    tail.read()
    write(path, "complete\npart")
    assert tail.read() == ["complete"]
    write(path, "ial\n")
    assert tail.read() == ["partial"]


def test_a_rotated_file_is_followed_from_its_top(tmp_path):
    path = tmp_path / "a.log"
    write(path, "old\n", "w")
    tail = FileTail(str(path))
    tail.read()
    os.replace(path, tmp_path / "a.log.1")
    # The new file is longer than the old offset, so only the file's identity can show that it is a new one.
    write(path, "fresh 1\nfresh 2\nfresh 3\n", "w")
    assert tail.read() == ["fresh 1", "fresh 2", "fresh 3"]


def test_a_truncated_file_is_read_from_the_top(tmp_path):
    path = tmp_path / "a.log"
    write(path, "a long line that was there\n" * 5, "w")
    tail = FileTail(str(path))
    tail.read()
    write(path, "after\n", "w")
    assert tail.read() == ["after"]


def test_a_file_that_appears_later_is_read_from_its_top(tmp_path):
    path = tmp_path / "later.log"
    tail = FileTail(str(path))
    assert tail.read() == []
    write(path, "one\ntwo\n", "w")
    assert tail.read() == ["one", "two"]


def test_a_missing_file_is_not_an_error(tmp_path):
    assert FileTail(str(tmp_path / "nope.log")).read() == []


def test_a_flood_is_cut_to_its_newest_part_without_a_broken_first_line(tmp_path):
    path = tmp_path / "a.log"
    write(path, "", "w")
    tail = FileTail(str(path), max_bytes=200)
    tail.read()
    write(path, "".join(f"line {i:04d}\n" for i in range(500)))
    lines = tail.read()
    assert lines and lines[-1] == "line 0499" and all(l.startswith("line ") and len(l) == 9 for l in lines)
    assert len(lines) < 30 and tail.read() == []


def test_a_huge_line_with_no_end_does_not_block_the_file(tmp_path):
    path = tmp_path / "a.log"
    write(path, "", "w")
    tail = FileTail(str(path), max_bytes=100)
    tail.read()
    write(path, "y" * 500)
    assert tail.read() == []
    write(path, "\nnext\n")
    assert "next" in tail.read()


# ---- choosing what to send

def make(i=0, status=500, message=None, level=None, source="caddy", path=None):
    return LogLine(
        occurred_at=(NOW + timedelta(seconds=i)).isoformat(), source=source, message=message or f"GET /p{i} returned {status}",
        level=level or ("error" if status >= 500 else "warning"), http_status=status, method="GET", path=path or f"/p{i}",
    )


def test_the_same_line_many_times_is_sent_once_with_a_count():
    out = select([make(i, message="GET /x returned 500", path="/x") for i in range(37)])
    assert len(out) == 1 and out[0].message == "GET /x returned 500 (x37)"


def test_scanner_noise_is_capped_and_never_pushes_out_a_5xx():
    scans = [make(i, status=404) for i in range(200)]
    real = make(500, status=500, message="GET /checkout returned 500")
    out = select([*scans, real])
    assert sum(1 for l in out if l.http_status == 404) == MAX_4XX_PER_CYCLE
    assert any(l.message == "GET /checkout returned 500" for l in out)


def test_a_cycle_never_sends_more_than_the_limit_and_keeps_the_worst_in_time_order():
    lines = [make(i, status=500) for i in range(120)] + [make(200 + i, status=404) for i in range(5)]
    out = select(lines)
    assert len(out) == MAX_LINES_PER_CYCLE
    assert [l.occurred_at for l in out] == sorted(l.occurred_at for l in out)
    assert all(l.http_status == 500 for l in out)


# ---- the reader

class FakeRuntime:
    def __init__(self, names, text="", error=None):
        self.names, self.text, self.error, self.asked = names, text, error, []

    def list_monitored(self):
        if isinstance(self.names, Exception):
            raise self.names
        return self.names

    def logs(self, name, since, tail):
        self.asked.append((name, since, tail))
        if self.error:
            raise self.error
        return self.text


def clock(*moments):
    it = iter(moments)
    return lambda: next(it)


def test_nothing_configured_means_nothing_is_read():
    reader = LogReader()
    assert reader.enabled is False and reader.read() == []


def test_caddy_nginx_and_container_lines_are_gathered_in_one_cycle(tmp_path):
    caddy_log, nginx_log = tmp_path / "caddy.log", tmp_path / "nginx.log"
    write(caddy_log, "", "w")
    write(nginx_log, "", "w")
    runtime = FakeRuntime(["app"], "")
    reader = LogReader(caddy=str(caddy_log), nginx_access=str(nginx_log), containers=runtime, clock=clock(NOW, NOW + timedelta(seconds=30)))
    assert reader.read() == []  # first cycle: files are read from their end
    write(caddy_log, caddy() + "\n" + caddy(status=200) + "\n")
    write(nginx_log, ACCESS + "\n")
    runtime.text = "2026-01-01T12:00:01Z OperationalError: database refused the connection\n2026-01-01T12:00:02Z request ok\n"
    lines = reader.read()
    assert sorted(l["source"] for l in lines) == ["caddy", "docker", "nginx"]
    assert all(set(l) >= {"occurred_at", "source", "message"} for l in lines)


def test_container_logs_start_from_now_and_overlap_by_one_second_without_repeats():
    text = "2026-01-01T12:00:05Z error: boom\n"
    runtime = FakeRuntime(["app"], text)
    reader = LogReader(containers=runtime, clock=clock(NOW, NOW + timedelta(seconds=30), NOW + timedelta(seconds=60)))
    first = reader.read()
    assert runtime.asked[0][1] == NOW  # nothing from before the collector started
    second = reader.read()
    assert runtime.asked[1][1] == NOW - timedelta(seconds=1)
    assert len(first) == 1 and second == []  # the same line again is not sent twice


def test_one_unreadable_source_does_not_stop_the_others(tmp_path):
    good = tmp_path / "caddy.log"
    write(good, "", "w")
    runtime = FakeRuntime(["app", "worker"], error=ActionFailed("Docker answered HTTP 500"))
    reader = LogReader(caddy=str(good), containers=runtime, clock=clock(NOW, NOW))
    reader.read()
    write(good, caddy() + "\n")
    assert [l["source"] for l in reader.read()] == ["caddy"]


def test_docker_not_reachable_is_not_an_error():
    reader = LogReader(containers=FakeRuntime(ActionFailed("no docker")), clock=clock(NOW))
    assert reader.read() == []


def test_container_logs_can_be_turned_off():
    runtime = FakeRuntime(["app"], "2026-01-01T12:00:05Z error: boom\n")
    reader = LogReader(containers=runtime, docker=False)
    assert reader.enabled is False and reader.read() == [] and runtime.asked == []


def test_a_runtime_without_logs_support_is_skipped():
    class Old:
        def list_monitored(self):
            return ["app"]

    assert LogReader(containers=Old(), clock=clock(NOW)).read() == []


# ---- Docker

def frame(stream, text):
    return bytes([stream, 0, 0, 0]) + len(text).to_bytes(4, "big") + text


def test_docker_frames_are_joined_and_plain_text_is_kept():
    assert demux_logs(frame(1, b"a\n") + frame(2, b"b\n")) == "a\nb\n"
    assert demux_logs(b"plain terminal output\n") == "plain terminal output\n"
    assert demux_logs(frame(1, b"cut")[:-1]).startswith("\x01")  # a broken frame is read as text, never an error
    assert demux_logs(b"") == ""


def test_the_docker_api_asks_for_stdout_and_stderr_since_a_time_with_a_cap():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"], seen["query"] = request.url.path, dict(request.url.params)
        return httpx.Response(200, content=frame(2, b"2026-01-01T12:00:00Z error: x\n"))

    api = DockerApi(client=httpx.Client(base_url="http://docker", transport=httpx.MockTransport(handler)))
    assert api.logs("app", NOW, 200) == "2026-01-01T12:00:00Z error: x\n"
    assert seen["path"] == "/containers/app/logs"
    assert seen["query"] == {"stdout": "1", "stderr": "1", "timestamps": "1", "since": str(int(NOW.timestamp())), "tail": "200"}


def test_the_docker_api_answers_nothing_for_a_missing_container_and_fails_on_other_errors():
    def make_api(code):
        return DockerApi(client=httpx.Client(base_url="http://docker", transport=httpx.MockTransport(lambda r: httpx.Response(code))))

    assert make_api(404).logs("gone", NOW, 10) == ""
    with pytest.raises(ActionFailed):
        make_api(500).logs("app", NOW, 10)


def test_the_docker_program_gets_a_fixed_argument_list_and_its_error_output():
    calls = []

    def merged(args, timeout):
        calls.append(args)
        return 0, "2026-01-01T12:00:00Z error: from stderr\n"

    cli = DockerCli(merged_runner=merged)
    assert "from stderr" in cli.logs("app", NOW, 50)
    assert calls[0] == ["docker", "logs", "--timestamps", "--since", str(int(NOW.timestamp())), "--tail", "50", "app"]
    assert DockerCli(merged_runner=lambda a, t: (1, "Error: No such container: x")).logs("x", NOW, 5) == ""
    with pytest.raises(ActionFailed):
        DockerCli(merged_runner=lambda a, t: (1, "permission denied")).logs("x", NOW, 5)


# ---- the payload and the cycle

METRICS = SystemMetrics(cpu_percent=10.0, cpu_steal_percent=0.0, cpu_iowait_percent=0.0, ram_percent=20.0, disk_percent=30.0)
CHECK = SiteCheck(is_up=True, http_status=200, response_time_ms=100)


def test_logs_are_in_the_payload_only_when_there_are_some():
    assert "logs" not in build_payload(NOW, METRICS, CHECK)
    assert "logs" not in build_payload(NOW, METRICS, CHECK, None, [])
    assert build_payload(NOW, METRICS, CHECK, None, [{"message": "x"}])["logs"] == [{"message": "x"}]


def test_a_failure_reading_logs_never_costs_the_sample_its_metrics():
    class Broken:
        enabled = True

        def read(self):
            raise RuntimeError("boom")

    assert collector_main._read_logs(Broken()) is None
    assert collector_main._read_logs(None) is None


class RecordingSender:
    def __init__(self):
        self.payloads, self.buffered = [], 0

    def send(self, payload):
        self.payloads.append(payload)


def test_a_cycle_sends_the_lines_with_the_sample(monkeypatch):
    class Settings:
        disk_path, site_url = "/", "https://shop.example"

    monkeypatch.setattr(collector_main, "collect_system_metrics", lambda path: METRICS)
    monkeypatch.setattr(collector_main, "check_site", lambda url: CHECK)

    class Reader:
        enabled, traffic = True, None

        def read(self):
            return [{"occurred_at": NOW.isoformat(), "source": "caddy", "message": "GET / returned 502"}]

    sender = RecordingSender()
    collector_main.collect_and_send(Settings(), sender, None, Reader())
    assert sender.payloads[0]["logs"][0]["message"] == "GET / returned 502"
