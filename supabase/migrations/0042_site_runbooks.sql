-- What the collector learned, once, about how the app is deployed on the server: the runbooks (redeploy / rollback of the whole app, redeploy
-- of each service) it can run after an approval. Names and the commands in words only: the commands themselves live on the server.
create table public.site_runbooks (
  site_id uuid primary key,
  tenant_id uuid not null,
  projects jsonb not null default '[]'::jsonb,
  runbooks jsonb not null default '[]'::jsonb,
  reported_at timestamptz not null default now(),
  foreign key (tenant_id, site_id) references public.sites (tenant_id, id) on delete cascade
);

create index site_runbooks_tenant_id_idx on public.site_runbooks (tenant_id);

alter table public.site_runbooks enable row level security;

create policy "members read own tenant site runbooks"
  on public.site_runbooks for select
  to authenticated
  using (tenant_id in (select private.user_tenant_ids()));
