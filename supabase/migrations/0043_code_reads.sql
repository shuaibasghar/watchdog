-- The assistant reading the website's code: a request waits here until the collector answers it (a few seconds), then it is only history.
-- Read only: a request is a kind (list, read, search) with a relative path or a search text. The owner has to switch it on for the site first.
create table public.code_reads (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  site_id uuid not null,
  action text not null check (action in ('list', 'read', 'search')),
  path text not null default '' check (char_length(path) <= 300),
  query text not null default '' check (char_length(query) <= 80),
  project text not null default '' check (char_length(project) <= 63),
  start_line integer not null default 1 check (start_line >= 1),
  status text not null default 'pending' check (status in ('pending', 'running', 'done', 'failed', 'expired')),
  result jsonb,
  error text check (error is null or char_length(error) <= 300),
  created_at timestamptz not null default now(),
  finished_at timestamptz,
  foreign key (tenant_id, site_id) references public.sites (tenant_id, id) on delete cascade
);

create index code_reads_site_pending_idx on public.code_reads (site_id, created_at) where status = 'pending';

alter table public.code_reads enable row level security;

-- The people of the account (who are the ones that switched code reading on) may read their own requests. Writes go through the API only.
create policy "members read own tenant code reads"
  on public.code_reads for select
  to authenticated
  using (tenant_id in (select private.user_tenant_ids()));
