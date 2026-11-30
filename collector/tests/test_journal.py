"""A Caddy that runs as a system service and logs to the journal: read with journalctl, only the unit "caddy", only what is new."""

import json
from datetime import datetime, timedelta, timezone

from collector.detect import Probe, detect
from collector.logs import JournalTail, LogReader

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)


def hit(uri, status=200):
    return json.dumps({"level": "info", "ts": 1, "logger": "http.log.access", "request": {"method": "GET", "uri": uri, "host": "x"}, "status": status})


class Clock:
    def __init__(self):
        self.t = NOW

    def __call__(self):
        self.t += timedelta(seconds=30)
        return self.t


def test_the_first_read_only_starts_the_clock_and_later_reads_ask_for_what_is_new():
    asked = []
    tail = JournalTail("caddy", run=lambda args: asked.append(args) or hit("/a") + "\n" + "caddy started\n", clock=Clock())
    assert tail.read() == [] and asked == []
    lines = tail.read()
    assert asked[0][:6] == ["-u", "caddy", "-o", "cat", "--no-pager", "-q"] and asked[0][6] == "--since" and asked[0][7].startswith("@")
    assert lines[0] == hit("/a") and len(lines) == 2


def test_only_the_caddy_unit_is_ever_asked_for():
    asked = []
    tail = JournalTail("caddy", run=lambda args: asked.append(args) or "", clock=Clock())
    tail.read()
    tail.read()
    assert all(a[1] == "caddy" for a in asked) and tail.path == "journal:caddy"


def test_the_reader_counts_requests_and_keeps_failures_from_the_journal():
    reader = LogReader(caddy_journal=True, clock=Clock())
    assert isinstance(reader._caddy, JournalTail)
    outputs = iter([hit("/a") + "\n" + hit("/a") + "\n" + hit("/gone", 404) + "\n"])
    reader._caddy._run = lambda args: next(outputs)
    reader.read()
    lines = reader.read()
    assert reader.traffic["requests"] == 3 and reader.traffic["top_path"] == "/a"
    assert [l["http_status"] for l in lines] == [404] and lines[0]["path"] == "/gone"


def test_a_log_file_given_by_hand_wins_over_the_journal(tmp_path):
    path = tmp_path / "c.log"
    path.write_text("", encoding="utf-8")
    reader = LogReader(caddy=str(path), caddy_journal=True)
    assert not isinstance(reader._caddy, JournalTail)


def test_a_journal_that_cannot_be_read_never_breaks_a_cycle():
    reader = LogReader(caddy_journal=True, clock=Clock())

    def boom(args):
        raise OSError("not allowed")

    reader._caddy._run = boom
    reader.read()
    assert reader.read() == []  # the warning is logged once; the cycle goes on


def test_detection_names_caddy_when_it_logs_to_the_journal():
    d = detect(None, None, Probe(caddy_journal=True), lambda p: False)
    assert d["proxy"] == "caddy"
    assert detect(None, None, Probe(caddy_journal=True, caddy_log_path="/x/c.log"), lambda p: False)["proxy"] == "none"  # a path was set but is not there
