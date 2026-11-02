-- Links Supabase Auth users to tenants. A user can see data of tenants they belong to.
create table public.tenant_members (
  tenant_id uuid not null references public.tenants (id) on delete cascade,
  user_id uuid not null references auth.users (id) on delete cascade,
  role text not null default 'owner' check (role in ('owner')),
  created_at timestamptz not null default now(),
  primary key (tenant_id, user_id)
);

-- Used by the RLS helper below: look up tenants by user.
create index tenant_members_user_id_tenant_id_idx on public.tenant_members (user_id, tenant_id);

alter table public.tenant_members enable row level security;

-- A logged-in user can read their own memberships. Writes go through the service role only.
create policy "members read own memberships"
  on public.tenant_members for select
  to authenticated
  using (user_id = (select auth.uid()));

-- RLS helper. Lives in a schema that is not exposed through the API.
-- security definer so policies on other tables do not re-run RLS on tenant_members.
create schema if not exists private;
revoke all on schema private from public;
grant usage on schema private to authenticated;

create or replace function private.user_tenant_ids()
returns setof uuid
language sql
stable
security definer
set search_path = ''
as $$
  select tenant_id from public.tenant_members where user_id = (select auth.uid());
$$;

revoke all on function private.user_tenant_ids() from public, anon;
grant execute on function private.user_tenant_ids() to authenticated;

-- Dashboard read policies for tables created earlier.
create policy "members read own tenants"
  on public.tenants for select
  to authenticated
  using (id in (select private.user_tenant_ids()));

create policy "members read own tenant sites"
  on public.sites for select
  to authenticated
  using (tenant_id in (select private.user_tenant_ids()));
