-- Links Supabase Auth users to tenants. A user can see data of tenants they belong to.
create table public.tenant_members (
  tenant_id uuid not null,
  user_id uuid not null references auth.users (id) on delete cascade,
  role text not null default 'owner' check (role in ('owner')),
  created_at timestamptz not null default now(),
  primary key (tenant_id, user_id)
);

create index tenant_members_user_id_idx on public.tenant_members (user_id);

alter table public.tenant_members enable row level security;

-- A logged-in user can read their own memberships. Writes go through the service role only.
create policy "members read own memberships"
  on public.tenant_members for select
  to authenticated
  using (user_id = (select auth.uid()));

-- Dashboard: a logged-in user can read sites of tenants they belong to.
create policy "members read own tenant sites"
  on public.sites for select
  to authenticated
  using (
    tenant_id in (
      select tenant_id from public.tenant_members
      where user_id = (select auth.uid())
    )
  );
