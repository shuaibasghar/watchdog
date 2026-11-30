-- The image a container runs (nginx:1.27), so the dashboard can say more about each container than its name.
-- A plain name only: the API refuses anything else before it is stored.
alter table public.site_services add column image text check (image is null or image ~ '^[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,119}$');
