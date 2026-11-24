-- A verified site keeps proving it owns its domain: the API looks up the TXT record again every few hours and counts the
-- checks in a row where it was missing. Enough of them suspend the site (until the owner verifies it again).
alter table public.sites
  add column txt_checked_at timestamptz,
  add column txt_missing_checks integer not null default 0 check (txt_missing_checks >= 0);
