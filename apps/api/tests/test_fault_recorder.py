"""infra/faults/record_demo.py: the start and end of each fault switched in the demo site's panel, written down for the evaluation."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def load():
    spec = importlib.util.spec_from_file_location("record_demo", ROOT / "infra" / "faults" / "record_demo.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["record_demo"] = module
    spec.loader.exec_module(module)
    return module


rd = load()


class Site:
    """The demo site's GET /_fault, answer by answer, and a clock that moves 5 s per check."""

    def __init__(self, answers):
        self.answers, self.asked, self.now = list(answers), [], 1_800_000_000.0

    def fetch(self, url, token):
        self.asked.append((url, token))
        return self.answers.pop(0)

    def clock(self):
        self.now += 5
        return self.now


def on(*faults):
    return 200, {"mode": faults[0]["mode"] if faults else "none", "faults": list(faults)}


SQLI = {"id": "f1", "mode": "attack", "params": {"kind": "sqli", "rate": 10}}
CPU = {"id": "f2", "mode": "cpu", "params": {"workers": 2}}


def run(tmp_path, answers):
    site = Site(answers)
    log = tmp_path / "faults.jsonl"
    rec = rd.Recorder("http://localhost/demo-site", "tok", log, 5.0, fetch=site.fetch, clock=site.clock)
    for _ in answers:
        rec.step()
    return rec, [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else [], site


def test_a_fault_switched_on_and_off_gives_a_start_and_an_end_with_its_duration(tmp_path):
    _, lines, site = run(tmp_path, [on(), on(SQLI), on(SQLI), on(SQLI), on()])
    assert [(l["event"], l["mode"]) for l in lines] == [("started", "attack"), ("ended", "attack")]
    end = lines[1]
    assert end["params"] == {"kind": "sqli", "rate": 10} and end["fault_id"] == "f1" and end["duration_s"] == 15.0
    assert end["simulated"] is False and end["resolution_s"] == 5.0 and end["started_at"] < end["ended_at"]
    assert site.asked[0] == ("http://localhost/demo-site/_fault", "tok")


def test_two_faults_at_once_are_kept_apart(tmp_path):
    _, lines, _ = run(tmp_path, [on(SQLI), on(SQLI, CPU), on(CPU), on()])
    assert [(l["event"], l["fault_id"]) for l in lines] == [("started", "f1"), ("started", "f2"), ("ended", "f1"), ("ended", "f2")]


def test_a_site_that_does_not_answer_is_written_as_unreachable_until_it_answers_again(tmp_path):
    _, lines, _ = run(tmp_path, [on(), (0, None), (502, None), on()])
    assert [(l["event"], l["mode"]) for l in lines] == [("started", "unreachable"), ("ended", "unreachable")]
    assert lines[1]["duration_s"] == 10.0 and lines[1]["fault_id"] is None


def test_a_wrong_token_stops_the_recorder_instead_of_writing_an_outage(tmp_path):
    site = Site([(404, None)])
    rec = rd.Recorder("http://localhost", "bad", tmp_path / "f.jsonl", 5.0, fetch=site.fetch, clock=site.clock)
    with pytest.raises(rd.Refused):
        rec.step()
    assert not (tmp_path / "f.jsonl").exists()


def test_a_redirect_is_not_followed_and_stops_the_recorder(tmp_path):
    site = Site([(301, None)])
    rec = rd.Recorder("http://localhost", "tok", tmp_path / "f.jsonl", 5.0, fetch=site.fetch, clock=site.clock)
    with pytest.raises(rd.Refused, match="redirects"):
        rec.step()


def test_the_real_fetch_does_not_follow_a_redirect_to_another_address():
    import http.server
    import threading

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(301)
            self.send_header("Location", "https://example.com/_fault")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        status, body = rd.fetch_json(f"http://127.0.0.1:{server.server_port}/_fault", "tok")
    finally:
        server.shutdown()
    assert status == 301 and body is None


def test_faults_still_on_when_it_stops_are_written_as_open(tmp_path):
    rec, _, _ = run(tmp_path, [on(CPU)])
    rec.close()
    last = json.loads((tmp_path / "faults.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert last["event"] == "ended" and last["open"] is True


def test_a_fault_without_an_id_is_named_by_its_mode_and_parameters(tmp_path):
    no_id = {"mode": "slow", "params": {"path": "/", "seconds": 3}}
    _, lines, _ = run(tmp_path, [on(no_id), on(no_id), on()])
    assert [l["event"] for l in lines] == ["started", "ended"]


@pytest.mark.parametrize("url", ["http://localhost/demo-site", "http://127.0.0.1:8000", "http://10.0.0.5", "http://demo-site:8000", "http://[::1]:8000/x"])
def test_only_machines_of_your_own_are_read(url):
    assert rd.check_url(url).startswith("http")


@pytest.mark.parametrize("url", ["https://dsgro.tech/demo-site", "http://8.8.8.8", "http://user:pw@localhost", "ftp://localhost", "http://localhost/?q=1", "nonsense"])
def test_public_or_odd_addresses_are_refused(url):
    with pytest.raises(rd.Refused):
        rd.check_url(url)


def test_the_trailing_slash_of_a_path_is_dropped():
    assert rd.check_url("http://localhost/demo-site/") == "http://localhost/demo-site"


def test_main_refuses_without_a_token(monkeypatch, capsys):
    monkeypatch.delenv("FAULT_TOKEN", raising=False)
    assert rd.main(["--url", "http://localhost"]) == 2
    assert "token" in capsys.readouterr().err


def test_main_refuses_a_public_address(capsys):
    assert rd.main(["--url", "https://example.com", "--token", "x"]) == 2
