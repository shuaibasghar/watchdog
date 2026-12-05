/** "5 minutes ago", "2 days ago". Used for last seen and incident times. */
export function timeAgo(iso: string | null, now = Date.now()): string {
  if (!iso) return "never";
  const seconds = Math.max(0, Math.round((now - Date.parse(iso)) / 1000));
  if (seconds < 10) return "just now";
  if (seconds < 60) return `${seconds} seconds ago`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} minute${minutes === 1 ? "" : "s"} ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} hour${hours === 1 ? "" : "s"} ago`;
  const days = Math.round(hours / 24);
  return `${days} day${days === 1 ? "" : "s"} ago`;
}

/** "in 9 minutes", or "expired" once the time has passed. */
export function timeLeft(iso: string, now = Date.now()): string {
  const minutes = Math.ceil((Date.parse(iso) - now) / 60_000);
  if (minutes <= 0) return "expired";
  return `${minutes} minute${minutes === 1 ? "" : "s"} left`;
}

export function formatDateTime(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

/** 90000 -> "1d 1h", 4000 -> "1h 6m", 0 -> "0s". */
export function formatUptime(totalSeconds: number): string {
  if (totalSeconds < 60) return `${totalSeconds}s`;
  const days = Math.floor(totalSeconds / 86400);
  const hours = Math.floor((totalSeconds % 86400) / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  if (days > 0) return `${days}d ${hours}h`;
  if (hours > 0) return `${hours}h ${minutes}m`;
  return `${minutes}m`;
}

export function formatPercent(value: number | null | undefined): string {
  return value === null || value === undefined ? "-" : `${Math.round(value)}%`;
}

/** "restart_pm2_process" -> "Restart pm2 process". */
export function humanize(slug: string): string {
  const text = slug.replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** "12s ago", "9m ago", "3h ago", "2d ago": the short form used on cards. */
export function shortAgo(iso: string | null, now = Date.now()): string {
  if (!iso) return "never";
  const seconds = Math.max(0, Math.round((now - Date.parse(iso)) / 1000));
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  return `${Math.floor(hours / 24)}d ago`;
}

/** A length of time: "14 min", "2 h 5 min", "3 d". */
export function formatSpan(ms: number): string {
  const minutes = Math.max(0, Math.floor(ms / 60_000));
  if (minutes < 1) return "under 1 min";
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return minutes % 60 ? `${hours} h ${minutes % 60} min` : `${hours} h`;
  return `${Math.floor(hours / 24)} d`;
}

/** Whole days from now until `iso`; negative once it has passed. */
export function daysUntil(iso: string, now = Date.now()): number {
  return Math.floor((Date.parse(iso) - now) / 86_400_000);
}

/** A readable name for an action request: "Restart acme-api process". */
export function describeAction(action: string, target: string): string {
  switch (action) {
    case "restart_container":
      return `Restart ${target} container`;
    case "restart_pm2_process":
      return `Restart ${target} process`;
    case "redeploy":
      return `Redeploy ${target}`;
    case "rollback":
      return `Roll back ${target}`;
    case "stop_container":
      return `Stop ${target} container`;
    case "start_container":
      return `Start ${target} container`;
    case "stop_pm2_process":
      return `Stop ${target} process`;
    case "start_pm2_process":
      return `Start ${target} process`;
    case "run_command":
      return "Run a command on the server";
    case "write_file":
      return "Change a file on the server";
    default:
      return `${humanize(action)} ${target}`;
  }
}
