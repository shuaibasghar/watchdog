-- One row per agent run: input, outcome, tokens, cost.
create table public.agent_runs (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  site_id uuid not null,
  incident_id uuid,
  channel text not null check (channel in ('web', 'whatsapp', 'incident')),
  input text not null,
  status text not null default 'running' check (status in ('running', 'completed', 'failed')),
  outcome text check (outcome in ('answered', 'unsure', 'refused', 'action_proposed', 'step_limit', 'error')),
  error text,
  prompt_tokens integer not null default 0,
  completion_tokens integer not null default 0,
  cost_usd numeric(10, 6) not null default 0,
  started_at timestamptz not null default now(),
  finished_at timestamptz,
  foreign key (tenant_id, site_id) references public.sites (tenant_id, id) on delete cascade,
  foreign key (tenant_id, incident_id) references public.incidents (tenant_id, id) on delete cascade,
  constraint agent_runs_tenant_id_id_key unique (tenant_id, id)
);

create index agent_runs_site_started_at_idx on public.agent_runs (site_id, started_at desc);
create index agent_runs_incident_id_idx on public.agent_runs (incident_id) where incident_id is not null;

alter table public.agent_runs enable row level security;

create policy "members read own tenant agent runs"
  on public.agent_runs for select
  to authenticated
  using (tenant_id in (select private.user_tenant_ids()));
