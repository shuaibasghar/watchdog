-- The people of an account who get alerts and may approve actions by WhatsApp, and the codes that prove a number.
--
-- `people` holds the contacts added in the dashboard. The logged-in owners are not in it: their number is in `profiles`.
create table public.people (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references public.tenants (id) on delete cascade,
  name text not null check (char_length(name) between 1 and 80),
  -- WhatsApp number in E.164 form (+ country code, digits only).
  phone text not null check (phone ~ '^\+[1-9][0-9]{7,14}$'),
  -- owner: may approve an action by WhatsApp (once the number is verified). viewer: only gets alerts.
  role text not null check (role in ('owner', 'viewer')),
  -- Set only after the person confirmed a code sent over WhatsApp. Never written from the browser.
  verified_at timestamptz,
  created_at timestamptz not null default now(),
  constraint people_tenant_phone_key unique (tenant_id, phone)
);

create index people_tenant_id_idx on public.people (tenant_id);

-- One number can be verified once: alerts and approvals are routed by it. Not unique before verification, so nobody can
-- block the real owner of a number by typing it first.
create unique index people_verified_phone_key on public.people (phone) where verified_at is not null;

alter table public.people enable row level security;

create policy "members read own tenant people"
  on public.people for select
  to authenticated
  using (tenant_id in (select private.user_tenant_ids()));

-- A code that was sent to a number. Only the API (service role) ever reads it: there is deliberately NO policy, so no
-- browser can see even the salted hash of a code.
create table public.phone_codes (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references public.tenants (id) on delete cascade,
  -- The user id of a login or the id of a contact.
  subject text not null,
  phone text not null,
  salt text not null,
  code_hash text not null,
  expires_at timestamptz not null,
  attempts integer not null default 0 check (attempts >= 0),
  sent_at timestamptz not null default now(),
  -- At most a few codes an hour for one number, counted from here.
  window_started_at timestamptz not null default now(),
  sends_in_window integer not null default 1 check (sends_in_window >= 0),
  constraint phone_codes_subject_key unique (subject)
);

alter table public.phone_codes enable row level security;
