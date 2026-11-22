-- Chart data for the dashboard: metrics averaged into time buckets, done in the database.
-- PostgREST returns at most 1000 rows per request and a site produces thousands of samples a
-- day, so the dashboard asks for a few hundred buckets instead of every sample.
--
-- security invoker: the caller's row level security still applies, so a member can only read
-- the samples of sites in their own tenants.
create or replace function public.site_metric_series(
  p_site_id uuid,
  p_since timestamptz,
  p_bucket_minutes integer
)
returns table (
  bucket timestamptz,
  cpu real,
  cpu_steal real,
  cpu_iowait real,
  ram real,
  disk real,
  response_ms integer,
  -- Share of checks that found the site up, 0 to 1. Null when no check was made.
  up_ratio real,
  samples integer
)
language sql
stable
security invoker
set search_path = public
as $$
  select
    date_bin(make_interval(mins => greatest(p_bucket_minutes, 1)), m.collected_at, timestamptz '2000-01-01 00:00:00+00'),
    avg(m.cpu_percent)::real,
    avg(m.cpu_steal_percent)::real,
    avg(m.cpu_iowait_percent)::real,
    avg(m.ram_percent)::real,
    avg(m.disk_percent)::real,
    avg(m.response_time_ms)::integer,
    avg(case when m.is_up then 1.0 when m.is_up = false then 0.0 end)::real,
    count(*)::integer
  from public.metrics m
  where m.site_id = p_site_id
    and m.collected_at >= p_since
  group by 1
  order by 1
$$;

-- Only logged-in users can call it (and RLS limits what they see).
revoke execute on function public.site_metric_series(uuid, timestamptz, integer) from public, anon;
grant execute on function public.site_metric_series(uuid, timestamptz, integer) to authenticated;
