-- Latest state of each site: one row per site, upserted on every ingest.
-- Small table, so it is the one fed to Supabase Realtime for live up/down and gauges.
create table public.site_status (
  site_id uuid primary key,
  tenant_id uuid not null,
  is_up boolean,
  cpu_percent real,
  ram_percent real,
  disk_percent real,
  response_time_ms integer,
  http_status integer,
  last_collected_at timestamptz,
  updated_at timestamptz not null default now(),
  foreign key (tenant_id, site_id) references public.sites (tenant_id, id) on delete cascade
);

create index site_status_tenant_id_idx on public.site_status (tenant_id);

create trigger site_status_set_updated_at
  before update on public.site_status
  for each row execute function public.set_updated_at();

alter table public.site_status enable row level security;

create policy "members read own tenant site status"
  on public.site_status for select
  to authenticated
  using (tenant_id in (select private.user_tenant_ids()));

alter publication supabase_realtime add table public.site_status;
