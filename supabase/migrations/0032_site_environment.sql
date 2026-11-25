-- What the collector found on the server (Docker or PM2, Caddy or Nginx, a few hints), written by the API from the
-- collector's report. Only words and counts: no paths, no file contents. Null until the collector has reported once.
alter table public.sites
  add column environment jsonb;
