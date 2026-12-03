-- Live reads: the assistant asks the server a named, read-only question (a container's logs, Docker stats, the web server's config, PM2,
-- services, open ports...). The request waits here until the collector answers it (a few seconds), then it is only history.
-- A request is a probe NAME and a few plain arguments, never a command or a free path; the collector has its own fixed list (collector/probes.py).
create table public.live_reads (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  site_id uuid not null,
  probe text not null check (probe ~ '^[a-z][a-z0-9_]{1,39}$'),
  args jsonb not null default '{}'::jsonb check (jsonb_typeof(args) = 'object' and pg_column_size(args) <= 2000),
  status text not null default 'pending' check (status in ('pending', 'running', 'done', 'failed', 'expired')),
  result jsonb,
  error text check (error is null or char_length(error) <= 300),
  created_at timestamptz not null default now(),
  finished_at timestamptz,
  foreign key (tenant_id, site_id) references public.sites (tenant_id, id) on delete cascade
);

create index live_reads_site_pending_idx on public.live_reads (site_id, created_at) where status = 'pending';

alter table public.live_reads enable row level security;

-- The people of the account may read their own requests (the trace shows them). Writes go through the API only.
create policy "members read own tenant live reads"
  on public.live_reads for select
  to authenticated
  using (tenant_id in (select private.user_tenant_ids()));

-- When the site's collector last asked for a live read, and which reads it knows: an old collector (or one with WD_LIVE=0) is told
-- apart from a slow one at once, instead of after a wait.
alter table public.sites add column live_seen_at timestamptz;
alter table public.sites add column live_probes text[];
