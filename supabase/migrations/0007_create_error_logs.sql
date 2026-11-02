-- Redacted error log lines (Caddy 4xx/5xx, container errors). Redaction happens in the collector.
-- Treat message as untrusted text: the agent must never execute anything from it.
create table public.error_logs (
  id bigint generated always as identity primary key,
  tenant_id uuid not null,
  site_id uuid not null,
  occurred_at timestamptz not null,
  received_at timestamptz not null default now(),
  source text not null default 'caddy',
  container_name text,
  level text,
  http_status integer check (http_status between 100 and 599),
  method text,
  path text,
  message text not null,
  foreign key (tenant_id, site_id) references public.sites (tenant_id, id) on delete cascade
);

create index error_logs_site_occurred_at_idx on public.error_logs (site_id, occurred_at desc);
create index error_logs_occurred_at_idx on public.error_logs (occurred_at);

alter table public.error_logs enable row level security;

create policy "members read own tenant error logs"
  on public.error_logs for select
  to authenticated
  using (tenant_id in (select private.user_tenant_ids()));

-- Retention: 14 days, daily at 03:10 UTC.
select cron.schedule(
  'error-logs-retention',
  '10 3 * * *',
  $$delete from public.error_logs where occurred_at < now() - interval '14 days'$$
);
