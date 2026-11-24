"""Domain expiry: the RDAP lookup, the daily job and the incident."""

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from app.domain_expiry import BOOTSTRAP_URL, LookupFailed, RdapLookup, candidates, parse_expiry
from app.domain_job import RETRY_AFTER_FAILURE, check_domains, evaluate_domain
from app.net_guard import UnsafeAddress

from tests.fakes import FakeDB

NOW = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)
TENANT, SITE, SITE2 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
BOOTSTRAP = {"services": [[["com", "net"], ["http://old.example/", "https://rdap.verisign.example/com/v1"]], [["uk"], ["https://rdap.nominet.example/"]], [["no-https"], ["http://x.example/"]]]}


def reply(expires: datetime | None):
    return {"events": [{"eventAction": "registration", "eventDate": "2020-01-01T00:00:00Z"}] + ([{"eventAction": "expiration", "eventDate": expires.strftime("%Y-%m-%dT%H:%M:%SZ")}] if expires else [])}


class Registry:
    """A fake fetch: the bootstrap list, and a domain table."""

    def __init__(self, domains=None, status=200, bootstrap=BOOTSTRAP):
        self.domains, self.status, self.bootstrap, self.calls = domains or {}, status, bootstrap, []

    def __call__(self, url):
        self.calls.append(url)
        if url == BOOTSTRAP_URL:
            return 200, self.bootstrap
        name = url.rsplit("/domain/", 1)[1]
        if self.status != 200:
            return self.status, None
        return (200, self.domains[name]) if name in self.domains else (404, {"errorCode": 404})


# ---- names

@pytest.mark.parametrize(
    "host,expected",
    [
        ("shop.com", ["shop.com"]),
        ("www.shop.com", ["www.shop.com", "shop.com"]),
        ("a.b.shop.co.uk", ["a.b.shop.co.uk", "b.shop.co.uk", "shop.co.uk", "co.uk"]),
        ("Shop.COM.", ["shop.com"]),
        ("xn--bcher-kva.example", ["xn--bcher-kva.example"]),
    ],
)
def test_candidate_names_run_from_the_host_down_to_two_labels(host, expected):
    assert candidates(host) == expected


@pytest.mark.parametrize("host", ["", "com", "a..com", "-a.com", "a-.com", "a b.com", "shop.com/evil", "shop.com?x=1", "shop.com#x", "sh@p.com", "shop.com:8080", "a.b.c.d.e.f.com" + "x" * 300, "ünï.com", "127.0.0.1/../x"])
def test_names_that_could_change_the_address_are_not_looked_up(host):
    assert candidates(host) == []


def test_a_long_host_is_cut_to_four_names():
    assert len(candidates("a.b.c.d.e.f.shop.com")) == 4


# ---- the reply

def test_the_expiration_event_is_found_among_others():
    assert parse_expiry(reply(NOW + timedelta(days=9))) == NOW + timedelta(days=9)


@pytest.mark.parametrize(
    "body",
    [None, [], "x", {}, {"events": None}, {"events": "x"}, {"events": [1, None, {}]}, {"events": [{"eventAction": "expiration"}]},
     {"events": [{"eventAction": "expiration", "eventDate": 5}]}, {"events": [{"eventAction": "expiration", "eventDate": "soon"}]}, {"events": [{"eventAction": "registration", "eventDate": "2020-01-01T00:00:00Z"}]}],
)
def test_a_reply_without_a_usable_date_gives_none(body):
    assert parse_expiry(body) is None


def test_a_date_without_a_zone_is_read_as_utc():
    assert parse_expiry({"events": [{"eventAction": "expiration", "eventDate": "2027-01-01T00:00:00"}]}) == datetime(2027, 1, 1, tzinfo=timezone.utc)


# ---- the lookup

def test_the_server_comes_from_the_https_entry_of_the_bootstrap_list():
    registry = Registry({"shop.com": reply(NOW + timedelta(days=20))})
    assert RdapLookup(registry).expiry("shop.com") == NOW + timedelta(days=20)
    assert registry.calls == [BOOTSTRAP_URL, "https://rdap.verisign.example/com/v1/domain/shop.com"]


def test_a_sub_domain_falls_back_to_the_registered_name_and_a_two_part_suffix_works():
    registry = Registry({"shop.co.uk": reply(NOW + timedelta(days=5))})
    assert RdapLookup(registry).expiry("www.shop.co.uk") == NOW + timedelta(days=5)
    assert registry.calls[1:] == ["https://rdap.nominet.example/domain/www.shop.co.uk", "https://rdap.nominet.example/domain/shop.co.uk"]


def test_a_name_the_registry_does_not_know_has_no_date():
    assert RdapLookup(Registry()).expiry("nothing.com") is None


def test_a_top_level_domain_without_a_service_or_without_https_has_no_date():
    assert RdapLookup(Registry()).expiry("shop.zz") is None
    assert RdapLookup(Registry()).expiry("shop.no-https") is None


def test_the_bootstrap_list_is_read_once_a_day_not_every_time():
    registry = Registry({"shop.com": reply(NOW)})
    now = [0.0]
    lookup = RdapLookup(registry, clock=lambda: now[0])
    lookup.expiry("shop.com")
    lookup.expiry("shop.com")
    assert registry.calls.count(BOOTSTRAP_URL) == 1
    now[0] = 24 * 3600 + 1
    lookup.expiry("shop.com")
    assert registry.calls.count(BOOTSTRAP_URL) == 2


@pytest.mark.parametrize("status", [429, 500, 503, 403])
def test_an_error_answer_is_a_failure_not_no_date(status):
    with pytest.raises(LookupFailed):
        RdapLookup(Registry({"shop.com": reply(NOW)}, status=status)).expiry("shop.com")


@pytest.mark.parametrize("bad", [None, [], {"services": []}, {"services": "x"}, {"services": [[1, 2]]}, {"services": [[["com"], []]]}])
def test_an_unusable_bootstrap_list_is_a_failure(bad):
    with pytest.raises(LookupFailed):
        RdapLookup(Registry(bootstrap=bad)).expiry("shop.com")


@pytest.mark.parametrize("error", [UnsafeAddress("x"), OSError("down"), RuntimeError("odd")])
def test_a_network_or_guard_error_is_a_failure(error):
    def broken(url):
        raise error

    with pytest.raises(LookupFailed):
        RdapLookup(broken).expiry("shop.com")


def test_a_host_that_cannot_be_made_into_an_address_is_never_sent():
    registry = Registry()
    assert RdapLookup(registry).expiry("shop.com/../admin") is None and registry.calls == []


# ---- the rule

@pytest.mark.parametrize("days,severity", [(30, "warning"), (8, "warning"), (7, "critical"), (0, "critical"), (-3, "critical")])
def test_the_incident_and_its_severity(days, severity):
    f = evaluate_domain(days).firing["domain_expiry"]
    assert f.severity == severity and f.evidence["days_left"] == days


def test_between_the_limits_it_neither_opens_nor_closes_and_a_renewal_closes_it():
    for days in (31, 40, 45):
        r = evaluate_domain(days)
        assert r.firing == {} and r.clear == set(), days
    assert evaluate_domain(46).clear == {"domain_expiry"}


def test_the_title_says_what_is_wrong():
    assert evaluate_domain(1).firing["domain_expiry"].title == "The domain name expires in 1 day"
    assert evaluate_domain(12).firing["domain_expiry"].title == "The domain name expires in 12 days"
    assert evaluate_domain(-1).firing["domain_expiry"].title == "The domain name has expired"


# ---- the job

def site_row(db, site=SITE, host="shop.com", status="active", checked=None):
    row = {"id": str(site), "tenant_id": str(TENANT), "hostname": host, "status": status, "domain_checked_at": checked}
    db.rows("sites").append(row)
    return row


def incidents(db, status=None):
    return [r for r in db.rows("incidents") if r["type"] == "domain_expiry" and (status is None or r["status"] == status)]


def test_a_site_close_to_expiry_gets_an_incident_and_the_date_is_stored():
    db = FakeDB()
    row = site_row(db)
    counts = check_domains(db, RdapLookup(Registry({"shop.com": reply(NOW + timedelta(days=10, hours=3))})), NOW)
    assert counts == {"checked": 1, "failed": 0}
    assert row["domain_expires_at"] == (NOW + timedelta(days=10, hours=3)).isoformat() and row["domain_checked_at"] == NOW.isoformat()
    [inc] = incidents(db, "open")
    assert inc["severity"] == "warning" and inc["evidence"]["days_left"] == 10 and inc["site_id"] == str(SITE) and inc["tenant_id"] == str(TENANT)


def test_a_renewal_closes_the_incident():
    db = FakeDB()
    site_row(db)
    check_domains(db, RdapLookup(Registry({"shop.com": reply(NOW + timedelta(days=3))})), NOW)
    check_domains(db, RdapLookup(Registry({"shop.com": reply(NOW + timedelta(days=400))})), NOW + timedelta(days=2))
    assert incidents(db, "open") == [] and len(incidents(db, "resolved")) == 1


def test_a_domain_far_from_expiry_opens_nothing():
    db = FakeDB()
    site_row(db)
    check_domains(db, RdapLookup(Registry({"shop.com": reply(NOW + timedelta(days=300))})), NOW)
    assert incidents(db) == []


def test_a_site_checked_less_than_a_day_ago_is_left_alone_and_an_older_one_is_checked():
    db = FakeDB()
    site_row(db, SITE, checked=(NOW - timedelta(hours=23)).isoformat())
    site_row(db, SITE2, host="other.com", checked=(NOW - timedelta(hours=25)).isoformat())
    registry = Registry({"other.com": reply(NOW + timedelta(days=2))})
    assert check_domains(db, RdapLookup(registry), NOW)["checked"] == 1
    assert all("shop.com" not in c for c in registry.calls)


def test_only_active_sites_are_looked_up():
    db = FakeDB()
    for status in ("pending_verification", "suspended"):
        site_row(db, uuid.uuid4(), status=status)
    registry = Registry()
    assert check_domains(db, RdapLookup(registry), NOW) == {"checked": 0, "failed": 0} and registry.calls == []


def test_a_failed_lookup_keeps_the_old_date_and_is_retried_in_about_an_hour():
    db = FakeDB()
    row = site_row(db)
    row["domain_expires_at"] = "2027-01-01T00:00:00+00:00"
    counts = check_domains(db, RdapLookup(Registry(status=503)), NOW)
    assert counts == {"checked": 0, "failed": 1} and row["domain_expires_at"] == "2027-01-01T00:00:00+00:00"
    assert datetime.fromisoformat(row["domain_checked_at"]) + timedelta(hours=24) == NOW + RETRY_AFTER_FAILURE
    assert check_domains(db, RdapLookup(Registry({"shop.com": reply(NOW + timedelta(days=2))})), NOW + timedelta(minutes=30))["checked"] == 0
    assert check_domains(db, RdapLookup(Registry({"shop.com": reply(NOW + timedelta(days=2))})), NOW + timedelta(minutes=61))["checked"] == 1


def test_a_failed_lookup_changes_no_incident():
    db = FakeDB()
    site_row(db)
    check_domains(db, RdapLookup(Registry({"shop.com": reply(NOW + timedelta(days=2))})), NOW)
    check_domains(db, RdapLookup(Registry(status=500)), NOW + timedelta(days=2))
    assert len(incidents(db, "open")) == 1


def test_no_date_from_the_registry_stores_nothing_and_opens_nothing():
    db = FakeDB()
    row = site_row(db)
    check_domains(db, RdapLookup(Registry()), NOW)
    assert row["domain_expires_at"] is None and row["domain_checked_at"] == NOW.isoformat() and incidents(db) == []


def test_two_sites_with_one_host_name_cause_one_lookup_and_one_round_is_limited():
    db = FakeDB()
    site_row(db, SITE)
    site_row(db, SITE2)
    registry = Registry({"shop.com": reply(NOW + timedelta(days=2))})
    check_domains(db, RdapLookup(registry), NOW)
    assert len([c for c in registry.calls if "/domain/" in c]) == 1
    db2 = FakeDB()
    for i in range(30):
        site_row(db2, uuid.uuid4(), host=f"s{i}.com")
    assert check_domains(db2, RdapLookup(Registry()), NOW)["checked"] == 20


def test_the_migration_adds_both_columns():
    sql = (Path(__file__).resolve().parents[3] / "supabase" / "migrations" / "0029_site_domain_expiry.sql").read_text(encoding="utf-8")
    assert "add column domain_expires_at timestamptz" in sql and "domain_checked_at timestamptz" in sql


def test_the_incident_type_is_allowed_by_the_database():
    sql = (Path(__file__).resolve().parents[3] / "supabase" / "migrations" / "0020_incident_types_and_severity.sql").read_text(encoding="utf-8")
    assert "'domain_expiry'" in sql
