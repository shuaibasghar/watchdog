-- Details a user adds during onboarding. One row per login (auth.users).
create table public.profiles (
  user_id uuid primary key references auth.users (id) on delete cascade,
  full_name text not null check (char_length(full_name) between 1 and 80),
  -- WhatsApp number in E.164 form (+ country code, digits only).
  phone text not null check (phone ~ '^\+[1-9][0-9]{7,14}$'),
  -- Set only after the user confirms a code sent over WhatsApp. Never written by the user.
  phone_verified_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- A phone number can be verified by one account only (alerts and approvals are routed by it).
-- Not unique before verification: otherwise anyone could type someone else's number and block
-- the real owner from using it.
create unique index profiles_verified_phone_key
  on public.profiles (phone)
  where phone_verified_at is not null;

create trigger profiles_set_updated_at
  before update on public.profiles
  for each row execute function public.set_updated_at();

alter table public.profiles enable row level security;

-- A user reads their own profile. Writes go through the API (service role), so
-- phone_verified_at cannot be set from the browser.
create policy "users read own profile"
  on public.profiles for select
  to authenticated
  using (user_id = (select auth.uid()));
