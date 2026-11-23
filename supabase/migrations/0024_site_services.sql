-- The containers and PM2 processes a collector reports for a site: one row per name, replaced on every sample.
-- Only names, a state, a health word, an uptime and a restart count: nothing else about the server is stored.
create table public.site_services (
  site_id uuid not null,
  tenant_id uuid not null,
  name text not null check (name ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$'),
  kind text not null check (kind in ('container', 'pm2')),
  state text not null check (state in ('running', 'restarting', 'stopped')),
  health text check (health in ('healthy', 'unhealthy', 'starting')),
  uptime_seconds integer check (uptime_seconds >= 0),
  restarts integer not null default 0 check (restarts >= 0),
  -- When the state last changed (set by the API, not by the collector's clock). "Stopped for 2 minutes" needs it.
  state_since timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (site_id, name),
  foreign key (tenant_id, site_id) references public.sites (tenant_id, id) on delete cascade
);

create index site_services_tenant_id_idx on public.site_services (tenant_id);

alter table public.site_services enable row level security;

create policy "members read own tenant site services"
  on public.site_services for select
  to authenticated
  using (tenant_id in (select private.user_tenant_ids()));

-- Small table, so the dashboard can show a container going down at once.
alter publication supabase_realtime add table public.site_services;
