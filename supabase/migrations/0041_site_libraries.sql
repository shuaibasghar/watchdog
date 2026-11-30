-- The website's own libraries (from its lock files) and what a public vulnerability database says about them.
--
-- 1. A new kind of incident: libraries the site uses have known security problems.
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
  'outdated_packages',
  'vulnerable_libraries'
));

-- 2. One row per site, replaced each time the collector reports. Only library names and versions are kept: no path, no code.
create table public.site_libraries (
  site_id uuid primary key,
  tenant_id uuid not null,
  projects jsonb not null default '[]'::jsonb,
  packages jsonb not null default '[]'::jsonb,
  package_count integer not null default 0 check (package_count >= 0),
  truncated boolean not null default false,
  packages_hash text not null,
  reported_at timestamptz not null default now(),
  -- When the list was last checked against the vulnerability database, and what was found (the most serious first).
  scanned_at timestamptz,
  vulnerabilities jsonb not null default '[]'::jsonb,
  foreign key (tenant_id, site_id) references public.sites (tenant_id, id) on delete cascade
);

create index site_libraries_tenant_id_idx on public.site_libraries (tenant_id);

alter table public.site_libraries enable row level security;

create policy "members read own tenant site libraries"
  on public.site_libraries for select
  to authenticated
  using (tenant_id in (select private.user_tenant_ids()));
