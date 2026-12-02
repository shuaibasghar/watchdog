-- Which language model the account's assistant uses: the provider (openai or anthropic) and the model name, chosen in the dashboard.
-- Null means the server's default (OpenAI, OPENAI_MODEL). Never a key: the keys come from the server's environment. Written by the API.
alter table public.tenants
  add column ai_settings jsonb;
