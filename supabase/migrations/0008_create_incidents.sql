-- Incidents created by the rule engine (no LLM). The agent fills in the diagnosis.
create table public.incidents (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  site_id uuid not null,
  type text not null check (type in (
    'site_down', 'error_spike', 'high_cpu', 'disk_pressure',
    'container_crash', 'collector_offline', 'ssl_expiry', 'domain_expiry'
  )),
  status text not null default 'open'
    check (status in ('open', 'diagnosing', 'awaiting_approval', 'resolved')),
  title text not null,
  -- Top-2 causes with evidence ids, confidence, or "unsure". Shape is owned by the agent.
  diagnosis jsonb,
  evidence jsonb not null default '[]'::jsonb,
  opened_at timestamptz not null default now(),
  resolved_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  foreign key (tenant_id, site_id) references public.sites (tenant_id, id) on delete cascade,
  constraint incidents_tenant_id_id_key unique (tenant_id, id)
);

-- Dedupe: one unresolved incident per type per site, so one problem is one incident.
create unique index incidents_one_open_per_type_key
  on public.incidents (site_id, type)
  where status <> 'resolved';

create index incidents_site_opened_at_idx on public.incidents (site_id, opened_at desc);

create trigger incidents_set_updated_at
  before update on public.incidents
  for each row execute function public.set_updated_at();

alter table public.incidents enable row level security;

create policy "members read own tenant incidents"
  on public.incidents for select
  to authenticated
  using (tenant_id in (select private.user_tenant_ids()));

alter publication supabase_realtime add table public.incidents;
