-- Reusable trigger function: keeps updated_at current on every UPDATE.
create or replace function public.set_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

-- Monitored sites. One row per website/VPS being watched.
create table public.sites (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  name text not null,
  url text not null,
  owner_phone text,
  collector_token_hash text,
  settings jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index sites_tenant_id_idx on public.sites (tenant_id);

-- Collector auth looks sites up by token hash on every push; one token = one site.
create unique index sites_collector_token_hash_key
  on public.sites (collector_token_hash)
  where collector_token_hash is not null;

create trigger sites_set_updated_at
  before update on public.sites
  for each row execute function public.set_updated_at();

-- RLS on with no policies: only the service role (backend/collector API) can access for now.
alter table public.sites enable row level security;
