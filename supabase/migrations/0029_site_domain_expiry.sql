-- When the site's domain name expires, as the registry's RDAP service says, and when we last asked.
-- Both are written by the API's daily job. Null expiry with a check time means the registry has no date for it.
alter table public.sites
  add column domain_expires_at timestamptz,
  add column domain_checked_at timestamptz;
