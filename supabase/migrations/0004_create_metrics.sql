-- Time-series samples. The collector sends them to the API (/ingest); the API writes here
-- with the service role. The collector itself never holds a Supabase key.
create table public.metrics (
  id bigint generated always as identity primary key,
  tenant_id uuid not null,
  site_id uuid not null,
  collected_at timestamptz not null,           -- collector clock (may be wrong)
  received_at timestamptz not null default now(), -- API clock
  cpu_percent real check (cpu_percent between 0 and 100),
  cpu_steal_percent real check (cpu_steal_percent between 0 and 100),
  ram_percent real check (ram_percent between 0 and 100),
  disk_percent real check (disk_percent between 0 and 100),
  response_time_ms integer check (response_time_ms >= 0),
  http_status integer check (http_status between 100 and 599),
  is_up boolean,
  -- tenant_id must match the site's tenant_id.
  foreign key (tenant_id, site_id) references public.sites (tenant_id, id) on delete cascade,
  -- Retry-safe: a re-sent sample cannot create a duplicate. Also serves "latest samples of a site".
  constraint metrics_site_id_collected_at_key unique (site_id, collected_at)
);

-- Retention job deletes by age.
create index metrics_collected_at_idx on public.metrics (collected_at);

alter table public.metrics enable row level security;

-- Dashboard: members read metrics of their tenants. Writes go through the service role only.
-- Not in the Realtime publication on purpose: charts poll every 15 to 30 s.
create policy "members read own tenant metrics"
  on public.metrics for select
  to authenticated
  using (tenant_id in (select private.user_tenant_ids()));
