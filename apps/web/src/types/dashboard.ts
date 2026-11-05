/** Shapes the dashboard screens work with. The dummy data and the real API both return these. */

export type SiteStatus = "up" | "down" | "pending";
export type Runtime = "docker" | "pm2";
export type Proxy = "caddy" | "nginx" | "none";

export type LatestMetrics = {
  cpu: number;
  cpuSteal: number | null;
  cpuIowait: number | null;
  ram: number;
  disk: number;
  /** Null when the site did not answer. */
  responseMs: number | null;
  httpStatus: number | null;
};

export type Service = {
  name: string;
  kind: "container" | "pm2";
  state: "running" | "restarting" | "stopped";
  uptimeSeconds: number;
  restarts: number;
};

export type ErrorLogEntry = {
  at: string;
  level: "error" | "warning";
  source: string;
  message: string;
};

export type Site = {
  id: string;
  name: string;
  hostname: string;
  url: string;
  /** Ownership: a site is "pending" until its DNS TXT record is verified. */
  ownership: "pending" | "active";
  status: SiteStatus;
  lastSeenAt: string | null;
  runtime: Runtime;
  proxy: Proxy;
  /** Actions (restart, redeploy, rollback) are off until the owner turns them on. */
  actionsEnabled: boolean;
  latest: LatestMetrics | null;
  openIncidents: number;
};

export type SiteDetail = Site & {
  services: Service[];
  errorLogs: ErrorLogEntry[];
  /** Only while ownership is "pending". */
  verification: { recordName: string; recordValue: string } | null;
};

export type MetricRange = "1h" | "6h" | "24h" | "7d";

export type MetricPoint = {
  /** Epoch milliseconds. */
  at: number;
  cpu: number;
  cpuSteal: number;
  cpuIowait: number;
  ram: number;
  disk: number;
  responseMs: number | null;
};

export type TraceStep = {
  id: string;
  at: string;
  kind: "observation" | "tool" | "decision" | "approval";
  title: string;
  detail: string;
};

export type IncidentType = "site_down" | "high_cpu" | "high_memory" | "disk_full" | "slow_response";

export type Incident = {
  id: string;
  siteId: string;
  siteName: string;
  type: IncidentType;
  severity: "critical" | "warning";
  status: "open" | "resolved";
  openedAt: string;
  resolvedAt: string | null;
  summary: string;
  steps: TraceStep[];
};

export type CommandAction = "restart_container" | "restart_pm2_process" | "redeploy" | "rollback";

export type CommandStatus = "pending_approval" | "succeeded" | "failed" | "rejected" | "expired";

export type Command = {
  id: string;
  siteId: string;
  siteName: string;
  incidentId: string | null;
  action: CommandAction;
  target: string;
  status: CommandStatus;
  reason: string;
  requestedAt: string;
  expiresAt: string;
  decidedAt: string | null;
  decidedBy: string | null;
};

export type AuditEntry = {
  id: string;
  at: string;
  actor: string;
  event: string;
  detail: string;
};

export type ChatAnswer = {
  answer: string;
  trace: TraceStep[];
};

/** Shown once, when a site is verified or its token is rotated. */
export type CollectorToken = { token: string };

/** The answer of an on-demand scan of one site. */
export type ScanResult = {
  siteId: string;
  siteName: string;
  status: "up" | "down";
  responseMs: number | null;
};
