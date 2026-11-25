-- Row level security, checked on a REAL database: two accounts, and what each one can and cannot do.
--
--   supabase test db
--
-- WRITTEN BUT NOT RUN YET. The static guard `apps/api/tests/test_rls_static.py` reads the migrations and runs anywhere;
-- this file needs a database with pgTAP (the Supabase CLI has it). Run it after `supabase db push` / `supabase start`, and
-- if a line fails because of a column or a default that differs from the migrations, fix the fixture, not the policy.
--
-- Everything runs inside a transaction that is rolled back, so no data is left behind.

begin;
select plan(21);

-- ---- two accounts, each with one user, one site and some data (made as the database owner, who bypasses RLS)
insert into auth.users (id, email) values
  ('00000000-0000-0000-0000-00000000a001', 'alice@example.test'),
  ('00000000-0000-0000-0000-00000000b001', 'bob@example.test');

insert into public.tenants (id, name) values
  ('00000000-0000-0000-0000-0000000000a1', 'Alice Shop'),
  ('00000000-0000-0000-0000-0000000000b1', 'Bob Store');

insert into public.tenant_members (tenant_id, user_id) values
  ('00000000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-00000000a001'),
  ('00000000-0000-0000-0000-0000000000b1', '00000000-0000-0000-0000-00000000b001');

insert into public.sites (id, tenant_id, name, url, hostname) values
  ('00000000-0000-0000-0000-0000000005a1', '00000000-0000-0000-0000-0000000000a1', 'Alice site', 'https://alice.example', 'alice.example'),
  ('00000000-0000-0000-0000-0000000005b1', '00000000-0000-0000-0000-0000000000b1', 'Bob site', 'https://bob.example', 'bob.example');

insert into public.metrics (tenant_id, site_id, collected_at, is_up) values
  ('00000000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000005a1', now(), true),
  ('00000000-0000-0000-0000-0000000000b1', '00000000-0000-0000-0000-0000000005b1', now(), true);

insert into public.commands (tenant_id, site_id, action, target, expires_at) values
  ('00000000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000005a1', 'restart_container', 'web', now() + interval '15 minutes'),
  ('00000000-0000-0000-0000-0000000000b1', '00000000-0000-0000-0000-0000000005b1', 'restart_container', 'web', now() + interval '15 minutes');

insert into public.audit_log (tenant_id, site_id, event, actor) values
  ('00000000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000005a1', 'requested', 'owner:alice'),
  ('00000000-0000-0000-0000-0000000000b1', '00000000-0000-0000-0000-0000000005b1', 'requested', 'owner:bob');

-- ---- Alice, logged in
set local role authenticated;
select set_config('request.jwt.claims', '{"sub":"00000000-0000-0000-0000-00000000a001","role":"authenticated"}', true);

select is((select count(*)::int from public.tenants), 1, 'alice sees one account');
select is((select name from public.tenants), 'Alice Shop', 'and it is her own');
select is((select count(*)::int from public.sites), 1, 'alice sees one site');
select is((select name from public.sites), 'Alice site', 'and it is her own');
select is((select count(*)::int from public.metrics), 1, 'alice sees only her own samples');
select is((select count(*)::int from public.commands), 1, 'alice sees only her own commands');
select is((select count(*)::int from public.audit_log), 1, 'alice sees only her own audit entries');
select is((select count(*)::int from public.tenant_members), 1, 'alice sees only her own membership');
select is(
  (select count(*)::int from public.sites where id = '00000000-0000-0000-0000-0000000005b1'), 0,
  'bob''s site cannot be found even by its exact id'
);
select is((select count(*)::int from public.site_metric_series('00000000-0000-0000-0000-0000000005b1', now() - interval '1 hour', 5)), 0, 'the chart function gives nothing for bob''s site');
select is((select count(*)::int from public.site_metric_series('00000000-0000-0000-0000-0000000005a1', now() - interval '1 hour', 5)), 1, 'and gives her own');

-- A logged-in user can read, and nothing else: every write goes through the API with the service role.
select throws_ok($$ insert into public.sites (tenant_id, name, url, hostname) values ('00000000-0000-0000-0000-0000000000a1', 'x', 'https://x.example', 'x.example') $$, '42501', null, 'alice cannot create a site');
select throws_ok($$ insert into public.commands (tenant_id, site_id, action, target, expires_at) values ('00000000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000005a1', 'restart_container', 'web', now()) $$, '42501', null, 'alice cannot create a command herself');
select throws_ok($$ insert into public.audit_log (tenant_id, site_id, event, actor) values ('00000000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000005a1', 'fake', 'owner:alice') $$, '42501', null, 'alice cannot write the audit log');

update public.sites set name = 'renamed' where id = '00000000-0000-0000-0000-0000000005a1';
update public.commands set status = 'approved';
delete from public.metrics;
delete from public.sites;

reset role;
select is((select name from public.sites where id = '00000000-0000-0000-0000-0000000005a1'), 'Alice site', 'an update by alice changed nothing');
select is((select count(*)::int from public.commands where status = 'approved'), 0, 'she could not approve a command');
select is((select count(*)::int from public.metrics), 2, 'a delete by alice removed nothing');
select is((select count(*)::int from public.sites), 2, 'neither did a delete of the sites');

-- ---- someone who is not logged in
set local role anon;
select throws_ok($$ select count(*) from public.sites $$, '42501', null, 'an anonymous visitor cannot read sites');
select throws_ok($$ select count(*) from public.metrics $$, '42501', null, 'nor samples');
select throws_ok($$ select private.user_tenant_ids() $$, '42501', null, 'nor the helper the policies use');
reset role;

select * from finish();
rollback;
