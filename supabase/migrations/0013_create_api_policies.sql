-- Expected call frequency per endpoint of the owner API, for redundant-polling detection.
create table public.api_policies (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  site_id uuid not null,
  method text not null default 'GET',
  endpoint text not null,
  max_calls_per_minute integer not null check (max_calls_per_minute > 0),
  confirmed_by_owner boolean not null default false,
  notes text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  foreign key (tenant_id, site_id) references public.sites (tenant_id, id) on delete cascade,
  constraint api_policies_site_method_endpoint_key unique (site_id, method, endpoint)
);

create trigger api_policies_set_updated_at
  before update on public.api_policies
  for each row execute function public.set_updated_at();

alter table public.api_policies enable row level security;

create policy "members read own tenant api policies"
  on public.api_policies for select
  to authenticated
  using (tenant_id in (select private.user_tenant_ids()));
