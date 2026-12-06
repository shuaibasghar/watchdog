-- Which language model answered each run (provider: openai or anthropic; model: its name), so the dashboard can show the tokens and
-- the cost per provider and per model. Null for runs from before this migration and for runs that used no model.
alter table public.agent_runs
  add column provider text check (provider is null or provider in ('openai', 'anthropic')),
  add column model text check (model is null or char_length(model) <= 80);

create index agent_runs_tenant_started_at_idx on public.agent_runs (tenant_id, started_at desc);
