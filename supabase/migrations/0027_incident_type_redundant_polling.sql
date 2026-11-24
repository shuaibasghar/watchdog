-- A new kind of incident: one path of the site is requested far too often (found from the access log counts).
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
  'redundant_polling'
));
