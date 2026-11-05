-- v1: a user owns at most one tenant. This also stops a double submit of the onboarding form
-- from creating two tenants for the same person.
create unique index tenant_members_one_owner_per_user_key
  on public.tenant_members (user_id)
  where role = 'owner';
