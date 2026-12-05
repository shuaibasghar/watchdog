-- Full control after approval: run any command on the server (run_command), or change a file (write_file).
-- What they do is in params (the command, or the path and the change), shown word for word to the owner before approval.
alter table public.commands drop constraint commands_action_check;

alter table public.commands add constraint commands_action_check
  check (action in (
    'restart_container', 'restart_pm2_process', 'redeploy', 'rollback',
    'stop_container', 'start_container', 'stop_pm2_process', 'start_pm2_process',
    'run_command', 'write_file'
  ));

-- A new kind of incident: new error or warning lines in the logs (any app error, not only the serious server messages of log_alert).
-- It opens like any incident, so the owner gets the usual WhatsApp alert with the lines.
alter table public.incidents drop constraint incidents_type_check;

alter table public.incidents add constraint incidents_type_check check (type in (
  'site_down',
  'slow_response',
  'high_cpu',
  'high_memory',
  'disk_pressure',
  'error_spike',
  'container_crash',
  'collector_offline',
  'ssl_expiry',
  'domain_expiry',
  'suspected_attack',
  'redundant_polling',
  'unreachable_outside',
  'security_probe',
  'log_alert',
  'outdated_packages',
  'vulnerable_libraries',
  'app_errors'
));
