-- The rule engine opens more kinds of incidents than the first version of the table allowed,
-- and the dashboard shows a severity next to each one.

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
  'suspected_attack'
));

-- critical: the site is down or about to be. warning: something to look at.
alter table public.incidents
  add column severity text not null default 'warning'
  check (severity in ('critical', 'warning'));
