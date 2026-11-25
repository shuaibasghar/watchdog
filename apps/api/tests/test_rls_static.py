"""A guard on the migrations themselves: row level security cannot quietly be left off a table, or opened too wide.

This reads the SQL text only. It does NOT prove that a database enforces anything: that is what
`supabase/tests/rls_isolation.test.sql` is for (run `supabase test db` against a real database). This test makes sure the
rules that file relies on are still in the migrations whenever someone adds a table or a policy.
"""

import re
from pathlib import Path

import pytest

MIGRATIONS = sorted((Path(__file__).resolve().parents[3] / "supabase" / "migrations").glob("*.sql"))


def sql(path: Path) -> str:
    text = re.sub(r"--[^\n]*", "", path.read_text(encoding="utf-8"))
    return " ".join(text.split())


ALL = " ".join(sql(p) for p in MIGRATIONS)
TABLES = re.findall(r"create table public\.(\w+)", ALL)
POLICIES = re.findall(r"create policy \"([^\"]+)\" on public\.(\w+) for (\w+) to (\w+) using \((.*?)\);", ALL)
# Tables a member of an account may read. `tenants` and `tenant_members` are read through the person, not through a tenant column.
TENANT_SCOPED = [t for t in TABLES if t not in {"tenants", "tenant_members", "profiles"}]


def test_the_migrations_were_found_and_describe_the_tables_we_know():
    assert len(MIGRATIONS) >= 30 and {"sites", "metrics", "incidents", "commands", "audit_log", "site_services", "domain_verifications"} <= set(TABLES)


@pytest.mark.parametrize("table", TABLES)
def test_every_table_has_row_level_security_switched_on(table):
    assert f"alter table public.{table} enable row level security" in ALL


# Tables that hold secrets and that no browser may read at all: RLS is on and there is deliberately NO policy, so only the API
# (service role) can touch them. A phone code is one of these: even its salted hash must not reach a browser.
SECRET_TABLES = {"phone_codes"}


@pytest.mark.parametrize("table", sorted(SECRET_TABLES))
def test_a_table_of_secrets_has_row_level_security_on_and_no_policy_at_all(table):
    assert f"alter table public.{table} enable row level security" in ALL
    assert [p for p in POLICIES if p[1] == table] == []
    assert not re.search(rf"grant [^;]* on public\.{table} to (?:anon|authenticated)", ALL)


@pytest.mark.parametrize("table", [t for t in TABLES if t not in SECRET_TABLES])
def test_every_table_has_a_read_policy_for_members_and_no_other_kind(table):
    policies = [p for p in POLICIES if p[1] == table]
    assert policies, f"{table} has RLS on and no policy: nobody could read it, not even its owner"
    # Everything the dashboard writes goes through the API with the service role, so there is no write policy at all.
    assert {p[2] for p in policies} == {"select"}


def test_no_policy_for_anyone_but_logged_in_users():
    assert POLICIES and {p[3] for p in POLICIES} == {"authenticated"}  # never anon, never public


def test_every_policy_ties_the_row_to_the_account_or_the_person_and_none_is_open():
    for name, table, _, _, condition in POLICIES:
        assert condition.strip().lower() not in {"true", "(true)", "1=1"}, name
        if table in TENANT_SCOPED:
            assert condition == "tenant_id in (select private.user_tenant_ids())", (name, condition)
        elif table in {"tenant_members", "profiles"}:
            assert condition == "user_id = (select auth.uid())", (name, condition)
        else:
            assert condition == "id in (select private.user_tenant_ids())", (name, condition)


# The one table whose account column may be empty: a WhatsApp message from a number nobody has verified yet must still be
# remembered (to ignore a repeat), and a row with no account is visible to nobody, because `null in (...)` is not true.
NULLABLE_TENANT = {"wa_messages"}


@pytest.mark.parametrize("table", TENANT_SCOPED)
def test_every_account_table_has_its_account_column(table):
    block = re.search(rf"create table public\.{table} \((.*?)\);", ALL)
    assert block, table
    if table in NULLABLE_TENANT:
        assert re.search(r"\btenant_id uuid references public\.tenants \(id\)", block.group(1)), table
    else:
        assert re.search(r"\btenant_id uuid not null\b", block.group(1)), table


@pytest.mark.parametrize("table", [t for t in TENANT_SCOPED if t != "sites"])
def test_a_table_that_names_a_site_cannot_name_a_site_of_another_account(table):
    block = re.search(rf"create table public\.{table} \((.*?)\);", ALL).group(1)
    if "site_id uuid" in block:
        # The pair (tenant, site) must exist in sites: a row with a site of another account is impossible by construction.
        assert re.search(r"foreign key \(tenant_id, site_id\) references public\.sites \(tenant_id, id\)", block), table


def test_the_lookup_function_the_policies_use_is_safe_to_expose():
    text = sql(next(p for p in MIGRATIONS if p.name.startswith("0003")))
    assert "security definer" in text and "set search_path" in text  # a definer function must pin its search path
    assert "revoke all on function private.user_tenant_ids() from public, anon" in text
    assert "grant execute on function private.user_tenant_ids() to authenticated" in text
    assert "revoke all on schema private from public" in text


def callable_functions(path: Path) -> list[tuple[str, str]]:
    """(name, text up to the body) of every public function that is not a trigger: those can be called through the API."""
    found = []
    for match in re.finditer(r"create (?:or replace )?function (public\.\w+)\((.*?)\$\$", sql(path)):
        if "returns trigger" not in match.group(0):
            found.append((match.group(1), match.group(0)))
    return found


def test_the_functions_the_dashboard_can_call_run_with_the_callers_rights_so_row_level_security_still_applies():
    seen = [(p.name, n, body) for p in MIGRATIONS for n, body in callable_functions(p)]
    assert any(n == "public.site_metric_series" for _, n, _ in seen)
    for file, name, body in seen:
        assert "security definer" not in body and "security invoker" in body, (file, name)


def test_functions_in_the_public_schema_are_not_callable_by_the_world():
    for path in MIGRATIONS:
        for name, _ in callable_functions(path):
            assert f"revoke execute on function {name}" in sql(path) and "from public, anon" in sql(path), (path.name, name)


def test_nothing_is_granted_to_anon_or_public_on_a_table():
    assert not re.search(r"grant (?:select|insert|update|delete|all)[^;]* to (?:anon|public)\b", ALL)


def test_only_tables_with_row_level_security_are_sent_live_to_browsers():
    live = re.findall(r"alter publication supabase_realtime add table public\.(\w+)", ALL)
    assert live and all(f"alter table public.{t} enable row level security" in ALL for t in live)
    assert "metrics" not in live  # thousands of rows a day: charts poll instead


def test_the_collector_has_no_database_key_so_no_policy_is_written_for_it():
    # The collector talks to the API with its own token; the tables have no policy for a service or collector role.
    assert not re.search(r"create policy [^;]* to (?:service_role|collector)", ALL)


def test_the_database_test_file_plans_exactly_the_checks_it_contains_and_is_rolled_back():
    text = (MIGRATIONS[0].parents[1] / "tests" / "database" / "rls_isolation.test.sql").read_text(encoding="utf-8")
    planned = int(re.search(r"select plan\((\d+)\);", text).group(1))
    assert planned == len(re.findall(r"^select (?:is|throws_ok)\(", text, re.M))
    assert text.rstrip().endswith("rollback;") and "begin;" in text  # it leaves no data behind
