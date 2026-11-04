-- CPU iowait: share of time the CPU waited for disk. Together with cpu_percent and
-- cpu_steal_percent it separates disk-bound, CPU-bound and noisy-neighbour slowness.
-- Linux only (null elsewhere), like cpu_steal_percent.
alter table public.metrics
  add column cpu_iowait_percent real check (cpu_iowait_percent between 0 and 100);
