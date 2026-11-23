-- What the approval flow needs on top of the commands table from 0011.

alter table public.commands
  -- Why the action was asked for, in plain words (shown on the approval card).
  add column reason text,
  -- Who asked: the agent while diagnosing, or the owner with a button on the dashboard.
  add column requested_by text not null default 'agent' check (requested_by in ('agent', 'owner')),
  -- Where the decision was made, and when. approved_by (from 0011) is kept for who approved.
  add column decided_via text check (decided_via in ('dashboard', 'whatsapp')),
  add column decided_by text,
  add column decided_at timestamptz;

-- The same action on the same target can wait, run or be approved only once at a time. The API
-- checks this too, but two requests arriving together would both pass the check; this cannot be raced.
create unique index commands_one_active_per_target_key
  on public.commands (site_id, action, target)
  where status in ('pending', 'approved', 'running');

-- One action at a time per site: a second approval has to wait until the first has finished.
create unique index commands_one_in_flight_per_site_key
  on public.commands (site_id)
  where status in ('approved', 'running');

-- The sweep that expires old requests looks at what is still open.
create index commands_open_expires_at_idx
  on public.commands (expires_at)
  where status in ('pending', 'approved', 'running');
