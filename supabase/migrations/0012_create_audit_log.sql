-- Append-only record of every proposal, approval, execution and result.
-- run_id / command_id / incident_id are plain uuids on purpose (no FK): the audit trail
-- must not be blocked or cascaded by changes to other tables.
create table public.audit_log (
  id bigint generated always as identity primary key,
  tenant_id uuid not null,
  site_id uuid not null,
  event text not null,  -- e.g. proposed, approved, rejected, expired, executed, succeeded, failed, refused
  actor text not null,  -- e.g. agent, owner:<phone or user id>, collector, system
  run_id uuid,
  command_id uuid,
  incident_id uuid,
  details jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  foreign key (tenant_id, site_id) references public.sites (tenant_id, id) on delete cascade
);

create index audit_log_site_created_at_idx on public.audit_log (site_id, created_at desc);
create index audit_log_command_id_idx on public.audit_log (command_id) where command_id is not null;

alter table public.audit_log enable row level security;

-- Read only for the dashboard; inserts come from the API via the service role.
create policy "members read own tenant audit log"
  on public.audit_log for select
  to authenticated
  using (tenant_id in (select private.user_tenant_ids()));
