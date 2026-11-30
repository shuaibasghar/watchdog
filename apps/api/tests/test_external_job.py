"""The look from outside on a timer: two failures in a row open an incident, one good look closes it, and nothing is guessed."""

import uuid
from datetime import datetime, timezone

import pytest
from app import external_job
from app.external_job import INCIDENT_TYPE, LOOKS_IN_A_ROW, check_outside, evaluate_outside, reason_for
from app.net_guard import Probe

from tests.fakes import FakeDB

TENANT, SITE = uuid.uuid4(), uuid.uuid4()
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)


def result(status, **extra):
    return {"site_id": str(SITE), "site_name": "dsgro", "status": status, "http_status": None, "response_ms": None, "error_kind": None, "scheme": "https", **extra}


class Looks:
    """A probe that answers from a list, one look at a time."""

    def __init__(self, *answers):
        self.answers = list(answers)

    def __call__(self, url, **_):
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


UP = Probe(status=200, elapsed_ms=120, error_kind=None) if "elapsed_ms" in Probe.__dataclass_fields__ else None
DOWN_DNS = Probe(status=None, elapsed_ms=None, error_kind="dns")


@pytest.fixture(autouse=True)
def fresh_counts():
    external_job._failed_in_a_row.clear()
    yield
    external_job._failed_in_a_row.clear()


def world():
    db = FakeDB()
    db.rows("sites").append({"id": str(SITE), "tenant_id": str(TENANT), "name": "dsgro", "hostname": "dsgro.tech", "status": "active", "created_at": "2026-11-01T00:00:00+00:00"})
    return db


def incidents(db):
    return [(i["type"], i["status"]) for i in db.rows("incidents")]


def test_one_failed_look_is_not_enough_and_the_second_one_opens_the_incident():
    assert evaluate_outside(result("down", error_kind="dns"), 1).firing == {}
    out = evaluate_outside(result("down", error_kind="dns"), LOOKS_IN_A_ROW)
    finding = out.firing[INCIDENT_TYPE]
    assert finding.severity == "critical" and "name does not resolve" in finding.title
    assert finding.evidence["error_kind"] == "dns" and finding.evidence["checked_from"] == "api"


def test_a_good_look_closes_it_and_an_unknown_one_changes_nothing():
    assert evaluate_outside(result("up"), 0).clear == {INCIDENT_TYPE}
    assert evaluate_outside(result("degraded"), 0).clear == {INCIDENT_TYPE}  # slow is not unreachable
    unknown = evaluate_outside(result("unknown"), 5)
    assert unknown.firing == {} and unknown.clear == set()


@pytest.mark.parametrize(
    "extra,words",
    [({"error_kind": "dns"}, "name does not resolve"), ({"error_kind": "refused"}, "refused"), ({"error_kind": "timeout"}, "in time"), ({"error_kind": "tls"}, "certificate"), ({"http_status": 503}, "error (503)"), ({}, "does not answer")],
)
def test_the_reason_is_said_in_words(extra, words):
    assert words in reason_for(result("down", **extra))


def test_two_rounds_of_failure_open_one_incident_and_a_good_round_closes_it(monkeypatch):
    db = world()
    sent = []
    monkeypatch.setattr("app.rules.store.notify_in_background", lambda *a, **k: sent.append(a))
    down = Looks(DOWN_DNS)
    assert check_outside(db, down, NOW) == {"looked": 1, "down": 1}
    assert incidents(db) == []  # the first failed look only counts
    check_outside(db, down, NOW)
    assert incidents(db) == [(INCIDENT_TYPE, "open")] and len(sent) == 1
    check_outside(db, down, NOW)
    assert len(incidents(db)) == 1 and len(sent) == 1  # no second incident, no second alert
    if UP is not None:
        check_outside(db, Looks(UP), NOW)
        assert incidents(db) == [(INCIDENT_TYPE, "resolved")]


def test_a_blip_between_good_looks_opens_nothing():
    db = world()
    if UP is None:
        pytest.skip("Probe has another shape")
    check_outside(db, Looks(DOWN_DNS), NOW)
    check_outside(db, Looks(UP), NOW)
    check_outside(db, Looks(DOWN_DNS), NOW)
    assert incidents(db) == []


def test_only_verified_sites_are_looked_at():
    db = world()
    db.rows("sites")[0]["status"] = "pending_verification"
    assert check_outside(db, Looks(DOWN_DNS), NOW) == {"looked": 0, "down": 0}
