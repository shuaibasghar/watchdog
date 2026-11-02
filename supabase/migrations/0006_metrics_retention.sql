-- Delete metrics older than 14 days, daily at 03:00 UTC.
-- Needs the pg_cron extension (enable under Database > Extensions on a cloud project).
create extension if not exists pg_cron;

select cron.schedule(
  'metrics-retention',
  '0 3 * * *',
  $$delete from public.metrics where collected_at < now() - interval '14 days'$$
);
