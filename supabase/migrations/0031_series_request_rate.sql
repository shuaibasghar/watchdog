-- The chart function now also returns how busy the site was: requests per minute, and the busiest path's requests per
-- minute, averaged over the samples of each bucket that have request counts (the collector sends them when it reads an
-- access log). Null when no sample of the bucket has them. The return type changes, so the function is dropped first.
drop function if exists public.site_metric_series(uuid, timestamptz, integer);

create function public.site_metric_series(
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
  samples integer,
  requests_per_min real,
  top_path_per_min real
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
    count(*)::integer,
    avg(m.requests * 60.0 / nullif(m.request_seconds, 0))::real,
    avg(m.top_path_requests * 60.0 / nullif(m.request_seconds, 0))::real
  from public.metrics m
  where m.site_id = p_site_id
    and m.collected_at >= p_since
  group by 1
  order by 1
$$;

revoke execute on function public.site_metric_series(uuid, timestamptz, integer) from public, anon;
grant execute on function public.site_metric_series(uuid, timestamptz, integer) to authenticated;
