-- WhatsApp messages: dedupe by Meta message id, conversation state, per-incident cost.
-- tenant_id is nullable because an inbound message from an unknown number must still be deduped.
create table public.wa_messages (
  id uuid primary key default gen_random_uuid(),
  wa_message_id text not null,
  tenant_id uuid references public.tenants (id) on delete cascade,
  incident_id uuid,
  direction text not null check (direction in ('in', 'out')),
  phone text not null,
  message_type text not null default 'text',
  is_template boolean not null default false,
  body text,
  status text,
  payload jsonb,
  created_at timestamptz not null default now(),
  -- Meta can deliver the same webhook more than once; this is the dedupe.
  constraint wa_messages_wa_message_id_key unique (wa_message_id)
);

create index wa_messages_phone_created_at_idx on public.wa_messages (phone, created_at desc);
create index wa_messages_incident_id_idx on public.wa_messages (incident_id) where incident_id is not null;

alter table public.wa_messages enable row level security;

create policy "members read own tenant wa messages"
  on public.wa_messages for select
  to authenticated
  using (tenant_id in (select private.user_tenant_ids()));
