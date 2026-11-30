-- The critic is a step of an agent run, and the owner's chat history needs the answer itself (the step line is cut short).
alter table public.agent_steps drop constraint agent_steps_step_type_check;
alter table public.agent_steps add constraint agent_steps_step_type_check check (step_type in (
  'intent', 'tool', 'rank', 'gate', 'policy', 'approval', 'verify', 'critic', 'reply'
));

alter table public.agent_runs add column reply text check (reply is null or char_length(reply) <= 4000);
