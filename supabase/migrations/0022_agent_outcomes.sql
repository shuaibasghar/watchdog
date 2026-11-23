-- More ways an agent run can end. "clarify": the question was too vague and the agent asked back.
-- "report_limit": the agent could not see the site (for example the collector is silent) and said so.
-- "budget": the run was stopped by its token budget.
alter table public.agent_runs drop constraint agent_runs_outcome_check;

alter table public.agent_runs add constraint agent_runs_outcome_check check (outcome in (
  'answered', 'unsure', 'refused', 'clarify', 'report_limit', 'action_proposed', 'step_limit', 'budget', 'error'
));
