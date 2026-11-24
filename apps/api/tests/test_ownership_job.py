"""Re-checking the DNS proof of ownership: a short outage suspends nobody, a removed record does."""

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from app.dns_verify import DnsResult
from app.ownership_job import RECHECK_AFTER, RETRY_AFTER_ERROR, SUSPEND_AFTER_MISSING, recheck_ownership

from tests.fakes import FakeDB

NOW = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)
TENANT, SITE, SITE2 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


def add_site(db, site=SITE, host="shop.com", status="active", method="dns_txt", checked=None, missing=0, token="tok-1", proven=True):
    row = {
        "id": str(site), "tenant_id": str(TENANT), "hostname": host, "status": status, "verification_method": method,
        "txt_checked_at": checked, "txt_missing_checks": missing, "collector_token_hash": "hash",
    }
    db.rows("sites").append(row)
    if token:
        db.rows("domain_verifications").append(
            {"site_id": str(site), "tenant_id": str(TENANT), "hostname": host, "token": token, "verified_at": NOW.isoformat() if proven else None}
        )
    return row


class Dns:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, host, token):
        self.calls.append((host, token))
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


def run(db, dns, at=NOW, **kw):
    return recheck_ownership(db, at, dns, **kw)


def test_a_record_that_is_there_resets_the_count_and_looks_for_the_proven_token():
    db = FakeDB()
    row = add_site(db, missing=2)
    dns = Dns(DnsResult.VERIFIED)
    assert run(db, dns) == {"present": 1, "missing": 0, "errors": 0, "suspended": 0}
    assert dns.calls == [("shop.com", "tok-1")] and row["txt_missing_checks"] == 0 and row["txt_checked_at"] == NOW.isoformat() and row["status"] == "active"


def test_a_missing_record_is_counted_and_the_site_stays_active_for_a_while():
    db = FakeDB()
    row = add_site(db)
    for i in range(SUSPEND_AFTER_MISSING - 1):
        run(db, Dns(DnsResult.NOT_FOUND), NOW + RECHECK_AFTER * i)
    assert row["status"] == "active" and row["txt_missing_checks"] == SUSPEND_AFTER_MISSING - 1 and row["collector_token_hash"] == "hash"


def test_enough_missing_checks_in_a_row_suspend_the_site_and_cut_its_token():
    db = FakeDB()
    row = add_site(db)
    counts = {}
    for i in range(SUSPEND_AFTER_MISSING):
        counts = run(db, Dns(DnsResult.NOT_FOUND), NOW + RECHECK_AFTER * i)
    assert counts["suspended"] == 1 and row["status"] == "suspended" and row["collector_token_hash"] is None
    [entry] = [r for r in db.rows("audit_log") if r["event"] == "site_suspended"]
    assert entry["actor"] == "system" and entry["site_id"] == str(SITE) and entry["details"]["missing_checks"] == SUSPEND_AFTER_MISSING


def test_one_good_check_in_between_starts_the_count_again():
    db = FakeDB()
    row = add_site(db)
    answers = [DnsResult.NOT_FOUND] * 3 + [DnsResult.VERIFIED] + [DnsResult.NOT_FOUND] * 3
    for i, answer in enumerate(answers):
        run(db, Dns(answer), NOW + RECHECK_AFTER * i)
    assert row["status"] == "active" and row["txt_missing_checks"] == 3


def test_a_failed_lookup_is_no_verdict_and_is_retried_in_about_an_hour():
    db = FakeDB()
    row = add_site(db, missing=3)
    assert run(db, Dns(DnsResult.ERROR))["errors"] == 1
    assert row["status"] == "active" and row["txt_missing_checks"] == 3
    assert datetime.fromisoformat(row["txt_checked_at"]) + RECHECK_AFTER == NOW + RETRY_AFTER_ERROR
    assert sum(run(db, Dns(DnsResult.NOT_FOUND), NOW + timedelta(minutes=30)).values()) == 0
    assert run(db, Dns(DnsResult.NOT_FOUND), NOW + timedelta(minutes=61))["suspended"] == 1


def test_a_site_checked_less_than_six_hours_ago_is_left_alone():
    db = FakeDB()
    add_site(db, checked=(NOW - timedelta(hours=5, minutes=59)).isoformat())
    dns = Dns(DnsResult.NOT_FOUND)
    assert sum(run(db, dns).values()) == 0 and dns.calls == []
    assert sum(run(db, dns, NOW + timedelta(minutes=2)).values()) == 1


@pytest.mark.parametrize("status,method", [("pending_verification", "dns_txt"), ("suspended", "dns_txt"), ("active", "admin")])
def test_only_active_sites_verified_by_dns_are_checked(status, method):
    db = FakeDB()
    add_site(db, status=status, method=method)
    dns = Dns(DnsResult.NOT_FOUND)
    assert sum(run(db, dns).values()) == 0 and dns.calls == []


def test_a_site_with_no_proven_challenge_is_skipped_not_suspended():
    db = FakeDB()
    row = add_site(db, token=None)
    add_site(db, SITE2, host="other.com", token="t", proven=False)
    dns = Dns(DnsResult.NOT_FOUND)
    assert sum(run(db, dns).values()) == 0 and dns.calls == [] and row["status"] == "active"


def test_the_newest_proof_is_the_one_looked_for_after_a_second_verification():
    db = FakeDB()
    add_site(db)
    db.rows("domain_verifications").append(
        {"site_id": str(SITE), "tenant_id": str(TENANT), "hostname": "shop.com", "token": "tok-2", "verified_at": (NOW + timedelta(days=1)).isoformat()}
    )
    db.rows("domain_verifications").append({"site_id": str(SITE), "tenant_id": str(TENANT), "hostname": "shop.com", "token": "open-challenge", "verified_at": None})
    dns = Dns(DnsResult.VERIFIED)
    run(db, dns, NOW + timedelta(days=2))
    assert dns.calls == [("shop.com", "tok-2")]


def test_suspending_expires_the_requests_that_were_waiting_and_only_for_that_site():
    db = FakeDB()
    row = add_site(db, missing=SUSPEND_AFTER_MISSING - 1)
    add_site(db, SITE2, host="other.com", token="t2")
    for cid, site, status in (("c1", SITE, "pending"), ("c2", SITE, "approved"), ("c3", SITE, "done"), ("c4", SITE2, "pending")):
        db.rows("commands").append({"id": cid, "tenant_id": str(TENANT), "site_id": str(site), "status": status, "action": "restart", "target": "web"})
    run(db, Dns(DnsResult.NOT_FOUND, DnsResult.VERIFIED))
    assert row["status"] == "suspended"
    assert {c["id"]: c["status"] for c in db.rows("commands")} == {"c1": "expired", "c2": "expired", "c3": "done", "c4": "pending"}
    assert len([r for r in db.rows("audit_log") if r["event"] == "expired"]) == 2


def test_two_sites_are_judged_separately():
    db = FakeDB()
    a = add_site(db, missing=SUSPEND_AFTER_MISSING - 1)
    b = add_site(db, SITE2, host="other.com", token="t2", missing=SUSPEND_AFTER_MISSING - 1)

    def dns(host, token):
        return DnsResult.NOT_FOUND if host == "shop.com" else DnsResult.VERIFIED

    run(db, dns)
    assert (a["status"], b["status"]) == ("suspended", "active") and b["txt_missing_checks"] == 0


def test_a_round_checks_at_most_the_limit_oldest_first():
    db = FakeDB()
    for i in range(5):
        add_site(db, uuid.uuid4(), host=f"s{i}.com", checked=(NOW - timedelta(days=5 - i)).isoformat(), token=f"t{i}")
    dns = Dns(DnsResult.VERIFIED)
    run(db, dns, limit=2)
    assert [h for h, _ in dns.calls] == ["s0.com", "s1.com"]


def test_a_site_that_is_suspended_meanwhile_is_not_suspended_twice():
    from app.ownership_job import suspend

    db = FakeDB()
    row = add_site(db)
    row["status"] = "suspended"
    assert suspend(db, row, NOW, 4) is False and [r for r in db.rows("audit_log") if r["event"] == "site_suspended"] == []


def test_the_migration_adds_the_two_columns():
    sql = (Path(__file__).resolve().parents[3] / "supabase" / "migrations" / "0030_site_txt_recheck.sql").read_text(encoding="utf-8")
    assert "add column txt_checked_at timestamptz" in sql and "txt_missing_checks integer not null default 0" in sql
