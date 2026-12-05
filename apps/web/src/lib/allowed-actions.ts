/** The only actions the agent can ever ask for. Mirrors the allowlist in the database. */
export const ALLOWED_ACTIONS = [
  "restart_container",
  "restart_pm2_process",
  "redeploy",
  "rollback",
  "stop_container",
  "start_container",
  "stop_pm2_process",
  "start_pm2_process",
  "run_command",
  "write_file",
] as const;
