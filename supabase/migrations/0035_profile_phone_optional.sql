-- Sign-up asks only for an email and a password. The WhatsApp number (and its code check) is put on hold,
-- so a profile may have no number yet. The format check still holds for a number that is given: a check
-- passes when the value is null, and the unique index on verified numbers ignores unverified rows.
alter table public.profiles alter column phone drop not null;
