import uuid

from scripts import ask_agent

from tests.fake_llm import ScriptedLLM, diagnosis, final, tool_call
from tests.test_demo_site_script import FakeAuthDB, user

EMAIL, USER_ID, TENANT = "owner@example.com", "user-1", str(uuid.uuid4())


def setup(sites=1):
    db = FakeAuthDB([user(EMAIL, USER_ID)])
    db.rows("tenant_members").append({"tenant_id": TENANT, "user_id": USER_ID, "role": "owner"})
    for i in range(sites):
        db.rows("sites").append({"id": str(uuid.uuid4()), "tenant_id": TENANT, "name": f"Site {i}", "hostname": f"s{i}.example-shop.com", "status": "active", "settings": {}, "created_at": f"2026-01-0{i + 1}T00:00:00+00:00"})
    return db


def run(db, capsys, *extra, llm=None, email=EMAIL):
    code = ask_agent.main(["--email", email, "--question", "Why is it down?", *extra], llm=llm, db=db)
    return code, capsys.readouterr().out


def llm():
    return ScriptedLLM(plans=[tool_call("get_status"), final()], ranking=diagnosis(("unknown", 0.5, ["E1"])), reply="I am not sure.")


def test_it_runs_the_agent_prints_the_steps_and_saves_the_run(capsys):
    db = setup()
    code, out = run(db, capsys, llm=llm())
    assert code == 0 and "Outcome:" in out and "[tool]" in out and "I am not sure." in out and "tokens" in out
    assert len(db.rows("agent_runs")) == 1 and db.rows("agent_steps")


def test_unknown_user_no_organization_and_no_site_are_explained(capsys):
    assert run(setup(), capsys, llm=llm(), email="nobody@example.com")[0] == 1
    db = FakeAuthDB([user(EMAIL, USER_ID)])
    code, out = run(db, capsys, llm=llm())
    assert code == 1 and "onboarding" in out
    db.rows("tenant_members").append({"tenant_id": TENANT, "user_id": USER_ID, "role": "owner"})
    code, out = run(db, capsys, llm=llm())
    assert code == 1 and "No active site" in out


def test_with_two_sites_the_user_must_choose(capsys):
    db = setup(sites=2)
    code, out = run(db, capsys, llm=llm())
    assert code == 1 and "s0.example-shop.com" in out and "s1.example-shop.com" in out and db.rows("agent_runs") == []
    assert run(db, capsys, "--site", "S1.Example-Shop.com", llm=llm())[0] == 0
    assert run(db, capsys, "--site", "missing.example-shop.com", llm=llm())[0] == 1


def test_another_accounts_site_is_never_used(capsys):
    db = setup(sites=0)
    db.rows("sites").append({"id": str(uuid.uuid4()), "tenant_id": "someone-else", "name": "Theirs", "hostname": "theirs.example-shop.com", "status": "active", "settings": {}})
    code, out = run(db, capsys, "--site", "theirs.example-shop.com", llm=llm())
    assert code == 1 and db.rows("agent_runs") == []


def test_without_a_key_it_says_so_instead_of_crashing(capsys, monkeypatch):
    monkeypatch.setattr(ask_agent, "get_settings", lambda: type("S", (), {"openai_api_key": "", "openai_model": "gpt-4o-mini"})())
    code, out = run(setup(), capsys)
    assert code == 1 and "OPENAI_API_KEY" in out
