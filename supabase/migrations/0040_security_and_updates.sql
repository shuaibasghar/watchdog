-- Security signs and out-of-date packages.
--
-- 1. Three new kinds of incident: someone probing or attacking the site, a serious message in the logs, packages that need updating.
alter table public.incidents drop constraint incidents_type_check;

alter table public.incidents add constraint incidents_type_check check (type in (
  'site_down',
  'slow_response',
  'high_cpu',
  'high_memory',
  'disk_pressure',
  'error_spike',
  'container_crash',
  'collector_offline',
  'ssl_expiry',
  'domain_expiry',
  'suspected_attack',
  'redundant_polling',
  'unreachable_outside',
  'security_probe',
  'log_alert',
  'outdated_packages'
));

-- 2. What the collector last said is out of date on the server: one row per site, replaced each time.
create table public.site_updates (
  site_id uuid primary key,
  tenant_id uuid not null,
  upgradable integer not null check (upgradable >= 0),
  security integer not null check (security >= 0 and security <= upgradable),
  reboot_required boolean not null default false,
  packages jsonb not null default '[]'::jsonb,
  os text check (os is null or char_length(os) <= 60),
  reported_at timestamptz not null default now(),
  foreign key (tenant_id, site_id) references public.sites (tenant_id, id) on delete cascade
);

create index site_updates_tenant_id_idx on public.site_updates (tenant_id);

alter table public.site_updates enable row level security;

create policy "members read own tenant site updates"
  on public.site_updates for select
  to authenticated
  using (tenant_id in (select private.user_tenant_ids()));
