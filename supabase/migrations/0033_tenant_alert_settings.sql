-- The account's alert settings (limits of the rule engine, how long an approval waits, quiet hours), written by the API.
-- Null means the defaults. The API checks every value before it is stored and ignores a stored value that is not valid.
alter table public.tenants
  add column alert_settings jsonb;
