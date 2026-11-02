-- Action queue. The API writes approved rows; the collector polls them through the API,
-- runs the allowlisted action and reports the result.
create table public.commands (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  site_id uuid not null,
  incident_id uuid,
  run_id uuid,
  -- Allowlist, enforced a third time at the database level. Adding an action needs a migration.
  action text not null check (action in ('restart_container', 'redeploy', 'rollback')),
  target text not null,
  params jsonb not null default '{}'::jsonb,
  status text not null default 'pending'
    check (status in ('pending', 'approved', 'rejected', 'expired', 'running', 'done', 'failed')),
  approved_by text,
  expires_at timestamptz not null,
  requested_at timestamptz not null default now(),
  approved_at timestamptz,
  started_at timestamptz,
  finished_at timestamptz,
  result jsonb,
  error text,
  updated_at timestamptz not null default now(),
  foreign key (tenant_id, site_id) references public.sites (tenant_id, id) on delete cascade,
  foreign key (tenant_id, incident_id) references public.incidents (tenant_id, id) on delete cascade,
  foreign key (tenant_id, run_id) references public.agent_runs (tenant_id, id) on delete cascade,
  constraint commands_tenant_id_id_key unique (tenant_id, id)
);

-- Collector poll: approved commands of one site.
create index commands_site_approved_idx on public.commands (site_id, approved_at)
  where status = 'approved';
create index commands_site_requested_at_idx on public.commands (site_id, requested_at desc);

create trigger commands_set_updated_at
  before update on public.commands
  for each row execute function public.set_updated_at();

alter table public.commands enable row level security;

create policy "members read own tenant commands"
  on public.commands for select
  to authenticated
  using (tenant_id in (select private.user_tenant_ids()));

alter publication supabase_realtime add table public.commands;
