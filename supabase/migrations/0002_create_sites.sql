-- Monitored sites. One row per website/VPS being watched.
create table public.sites (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references public.tenants (id) on delete cascade,
  name text not null,
  url text not null,
  owner_phone text,
  collector_token_hash text,
  settings jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  -- Lets child tables use a composite FK (tenant_id, site_id) so tenant_id can never mismatch.
  constraint sites_tenant_id_id_key unique (tenant_id, id)
);

create index sites_tenant_id_idx on public.sites (tenant_id);

-- Collector auth looks sites up by token hash on every push; one token = one site.
create unique index sites_collector_token_hash_key
  on public.sites (collector_token_hash)
  where collector_token_hash is not null;

create trigger sites_set_updated_at
  before update on public.sites
  for each row execute function public.set_updated_at();

-- RLS on; read policy is added in 0003 once the membership helper exists.
alter table public.sites enable row level security;
