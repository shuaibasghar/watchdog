-- Trace of an agent run: every graph step and tool call. Feeds the trace panel.
create table public.agent_steps (
  id bigint generated always as identity primary key,
  tenant_id uuid not null,
  run_id uuid not null,
  step_index integer not null check (step_index >= 1),
  step_type text not null check (step_type in (
    'intent', 'tool', 'rank', 'gate', 'policy', 'approval', 'verify', 'reply'
  )),
  tool_name text,
  tool_args jsonb,
  result_summary text,
  duration_ms integer check (duration_ms >= 0),
  created_at timestamptz not null default now(),
  foreign key (tenant_id, run_id) references public.agent_runs (tenant_id, id) on delete cascade,
  constraint agent_steps_run_id_step_index_key unique (run_id, step_index)
);

alter table public.agent_steps enable row level security;

create policy "members read own tenant agent steps"
  on public.agent_steps for select
  to authenticated
  using (tenant_id in (select private.user_tenant_ids()));

alter publication supabase_realtime add table public.agent_steps;
