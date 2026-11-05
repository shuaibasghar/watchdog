-- Site ownership for multi-tenant onboarding: a user adds a hostname, proves control of it
-- with a DNS TXT record, and only then does the site become active.

alter table public.sites
  add column hostname text,
  add column status text not null default 'pending_verification'
    check (status in ('pending_verification', 'active', 'suspended')),
  add column verified_at timestamptz,
  add column verification_method text check (verification_method in ('dns_txt', 'admin'));

-- Rows that exist before this migration were created by an admin (the demo seed).
update public.sites
set hostname = lower(substring(url from '^https?://([^/:?#]+)')),
    status = 'active',
    verified_at = now(),
    verification_method = 'admin';

alter table public.sites alter column hostname set not null;

-- An active site always says how and when it was verified.
alter table public.sites add constraint sites_active_is_verified
  check (status <> 'active' or (verified_at is not null and verification_method is not null));

-- A tenant lists a hostname once.
alter table public.sites add constraint sites_tenant_id_hostname_key unique (tenant_id, hostname);

-- Only one tenant can hold a hostname as active. Anyone may add it as pending, but only the
-- tenant that proves control of the DNS gets it, and a second tenant cannot take it over
-- until the first one is suspended (for example when its TXT record disappears).
create unique index sites_active_hostname_key on public.sites (hostname) where status = 'active';

-- Pending DNS challenges. The token is not secret: the user publishes it in DNS.
create table public.domain_verifications (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  site_id uuid not null,
  hostname text not null,
  token text not null,
  expires_at timestamptz not null,
  attempts integer not null default 0,
  last_attempt_at timestamptz,
  verified_at timestamptz,
  created_at timestamptz not null default now(),
  foreign key (tenant_id, site_id) references public.sites (tenant_id, id) on delete cascade
);

-- At most one open (unverified) challenge per site.
create unique index domain_verifications_one_open_per_site_key
  on public.domain_verifications (site_id)
  where verified_at is null;

alter table public.domain_verifications enable row level security;

-- Members can read their own challenges (to show the TXT record to add). Writes go through the API.
create policy "members read own tenant domain verifications"
  on public.domain_verifications for select
  to authenticated
  using (tenant_id in (select private.user_tenant_ids()));
