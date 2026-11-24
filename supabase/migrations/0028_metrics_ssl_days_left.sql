-- Days left on the site's TLS certificate, as the collector measured it (it asks every few hours and repeats the last
-- answer with each sample). -1 means the certificate has expired. Null when unknown or the site is plain http.
alter table public.metrics
  add column ssl_days_left integer check (ssl_days_left between -1 and 3650);
