-- A WhatsApp number that someone typed in is now taken as confirmed (there is no code step, and the dashboard no longer shows
-- "not verified"). This marks the numbers that were saved before as confirmed too.
--
-- Only numbers that appear once in their table are touched: a number saved twice would break the unique index of confirmed
-- numbers, and that case is left for a person to decide.
update public.profiles p
set phone_verified_at = now()
where p.phone is not null
  and p.phone_verified_at is null
  and (select count(*) from public.profiles q where q.phone = p.phone) = 1
  and not exists (select 1 from public.people c where c.phone = p.phone and c.verified_at is not null);

update public.people c
set verified_at = now()
where c.phone is not null
  and c.verified_at is null
  and (select count(*) from public.people q where q.phone = c.phone) = 1
  and not exists (select 1 from public.profiles p where p.phone = c.phone and p.phone_verified_at is not null);
