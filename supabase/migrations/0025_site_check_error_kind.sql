-- Why a site check got no answer: a fixed word chosen by the collector, never free text (an exception message can carry
-- the address). Null when the site answered. Stored with each sample and on the live status row.
alter table public.metrics
  add column error_kind text check (error_kind in ('timeout', 'dns', 'refused', 'tls', 'redirects', 'deadline', 'bad_url', 'other'));

alter table public.site_status
  add column error_kind text check (error_kind in ('timeout', 'dns', 'refused', 'tls', 'redirects', 'deadline', 'bad_url', 'other'));
