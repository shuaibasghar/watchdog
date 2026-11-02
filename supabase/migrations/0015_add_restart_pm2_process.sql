-- PM2-hosted sites: allow restarting a PM2 process. The allowlist stays closed;
-- this is the only action added besides the Docker ones.
alter table public.commands drop constraint commands_action_check;

alter table public.commands add constraint commands_action_check
  check (action in ('restart_container', 'restart_pm2_process', 'redeploy', 'rollback'));
