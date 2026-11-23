from types import SimpleNamespace

from app.security import hash_token
from scripts import create_demo_site

from tests.fakes import FakeDB

EMAIL = "owner@example.com"
USER_ID, TENANT_ID = "user-1", "tenant-1"


class FakeAuthDB(FakeDB):
    """FakeDB plus the one auth call the script makes."""

    def __init__(self, users):
        super().__init__()
        self.auth = SimpleNamespace(admin=SimpleNamespace(list_users=lambda page=None, per_page=None: users if page in (None, 1) else []))


def run(db, monkeypatch, capsys, email=EMAIL):
    monkeypatch.setattr(create_demo_site, "get_supabase", lambda: db)
    monkeypatch.setattr("sys.argv", ["create_demo_site", "--email", email])
    code = create_demo_site.main()
    return code, capsys.readouterr().out


def user(email=EMAIL, id_=USER_ID):
    return SimpleNamespace(id=id_, email=email)


def test_unknown_email_is_refused_and_nothing_is_created(monkeypatch, capsys):
    db = FakeAuthDB([user("someone@else.com")])
    code, out = run(db, monkeypatch, capsys)
    assert code == 1 and "No user" in out and db.rows("sites") == []


def test_user_without_an_organization_is_told_to_finish_onboarding(monkeypatch, capsys):
    db = FakeAuthDB([user()])
    code, out = run(db, monkeypatch, capsys)
    assert code == 1 and "onboarding" in out and db.rows("sites") == []


def test_creates_one_active_site_in_the_users_tenant_and_prints_a_working_token(monkeypatch, capsys):
    db = FakeAuthDB([user()])
    db.rows("tenant_members").append({"tenant_id": TENANT_ID, "user_id": USER_ID, "role": "owner"})
    code, out = run(db, monkeypatch, capsys)

    assert code == 0
    [site] = db.rows("sites")
    assert site["tenant_id"] == TENANT_ID and site["status"] == "active" and site["verification_method"] == "admin"
    assert site["hostname"] == create_demo_site.HOSTNAME
    assert site["settings"]["containers"] == ["watchdog-demo-site"]

    # The printed token is the one whose hash was stored, and only the hash is stored.
    token = next(line.split("=", 1)[1] for line in out.splitlines() if line.startswith("COLLECTOR_TOKEN="))
    assert site["collector_token_hash"] == hash_token(token)
    assert token not in str(site)


def test_email_matching_ignores_case(monkeypatch, capsys):
    db = FakeAuthDB([user("Owner@Example.com")])
    db.rows("tenant_members").append({"tenant_id": TENANT_ID, "user_id": USER_ID, "role": "owner"})
    assert run(db, monkeypatch, capsys, email="  OWNER@example.COM ")[0] == 0


def test_running_again_gives_a_new_token_for_the_same_site(monkeypatch, capsys):
    db = FakeAuthDB([user()])
    db.rows("tenant_members").append({"tenant_id": TENANT_ID, "user_id": USER_ID, "role": "owner"})
    run(db, monkeypatch, capsys)
    first_hash = db.rows("sites")[0]["collector_token_hash"]
    code, _ = run(db, monkeypatch, capsys)
    assert code == 0 and len(db.rows("sites")) == 1
    assert db.rows("sites")[0]["collector_token_hash"] != first_hash


def test_a_database_error_is_reported_not_raised(monkeypatch, capsys):
    db = FakeAuthDB([user()])
    db.rows("tenant_members").append({"tenant_id": TENANT_ID, "user_id": USER_ID, "role": "owner"})
    db.fail_inserts["sites"] = RuntimeError("database down")
    code, out = run(db, monkeypatch, capsys)
    assert code == 1 and "Could not create" in out
