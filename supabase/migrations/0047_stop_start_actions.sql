-- Stop and start a container or a PM2 process, asked for in chat and run only after the owner approves.
-- The same opt-ins as a restart: the site's allowed list, the label watchdog.allow=true (or PM2_ALLOWLIST) on the server.
alter table public.commands drop constraint commands_action_check;

alter table public.commands add constraint commands_action_check
  check (action in (
    'restart_container', 'restart_pm2_process', 'redeploy', 'rollback',
    'stop_container', 'start_container', 'stop_pm2_process', 'start_pm2_process'
  ));
