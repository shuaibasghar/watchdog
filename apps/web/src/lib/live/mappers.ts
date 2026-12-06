/**
 * Turns database rows into the shapes the dashboard screens use.
 *
 * Plain functions with no imports besides types, so they can be tested without a browser or a
 * database (see `scripts/check-live-mappers.mts`, run with `npm run check:live`).
 */
import type {
  AgentOutcome,
  RunAction,
  AuditEntry,
  ChatAnswer,
  Command,
  CommandAction,
  CommandStatus,
  Confidence,
  Detected,
  PendingRequest,
  Person,
  AiProviderId,
  AiSettings,
  AlertSettings,
  ScanResult,
  Diagnosis,
  ErrorLogEntry,
  Service,
  Incident,
  IncidentSummary,
  IncidentType,
  MetricPoint,
  Proxy,
  Runtime,
  Site,
  SiteDetail,
  SiteStatus,
  TraceStep,
} from "../../types/dashboard";

/** No report for this long means the collector went quiet (the API uses the same 120 s). */
export const COLLECTOR_SILENT_MS = 120_000;

export type SiteRow = {
  id: string;
  name: string;
  url: string;
  hostname: string;
  /** pending_verification, active or suspended. */
  status: string;
  settings: Record<string, unknown> | null;
  /** What the collector found on the server; written by the API. */
  environment?: unknown;
  /** When the domain name expires, from the daily registry check (null until the first answer, or when the registry gives no date). */
  domain_expires_at?: string | null;
};

export type StatusRow = {
  site_id: string;
  is_up: boolean | null;
  cpu_percent: number | null;
  ram_percent: number | null;
  disk_percent: number | null;
  response_time_ms: number | null;
  http_status: number | null;
  /** Set by the API's clock on every sample, so a collector with a wrong clock cannot hide. */
  updated_at: string;
};

export type IncidentRow = {
  id: string;
  site_id: string;
  type: string;
  severity: string | null;
  /** open, diagnosing, awaiting_approval or resolved. */
  status: string;
  title: string;
  diagnosis: unknown;
  evidence: unknown;
  opened_at: string;
  resolved_at: string | null;
};

export type ServiceRow = {
  name: string;
  /** container or pm2. */
  kind: string;
  /** running, restarting or stopped. */
  state: string;
  health: string | null;
  uptime_seconds: number | null;
  restarts: number | null;
  image?: string | null;
};

/** A reported container or process. Anything unexpected is shown as stopped rather than as running. */
export function mapService(row: ServiceRow): Service {
  return {
    name: row.name,
    kind: row.kind === "pm2" ? "pm2" : "container",
    state:
      row.state === "running" || row.state === "restarting"
        ? row.state
        : "stopped",
    uptimeSeconds: row.uptime_seconds ?? 0,
    restarts: row.restarts ?? 0,
    health:
      row.health === "healthy" ||
      row.health === "unhealthy" ||
      row.health === "starting"
        ? row.health
        : null,
    image: typeof row.image === "string" && row.image ? row.image : null,
  };
}

export type ErrorLogRow = {
  id: number;
  occurred_at: string;
  source: string;
  container_name: string | null;
  level: string | null;
  http_status: number | null;
  message: string;
};

export type SeriesRow = {
  bucket: string;
  cpu: number | null;
  cpu_steal: number | null;
  cpu_iowait: number | null;
  ram: number | null;
  disk: number | null;
  response_ms: number | null;
  up_ratio: number | null;
  samples: number;
  requests_per_min: number | null;
  top_path_per_min: number | null;
};

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

const strings = (value: unknown): string[] =>
  Array.isArray(value)
    ? value.filter((v): v is string => typeof v === "string")
    : [];

// ---- sites

export function readSettings(row: SiteRow): {
  runtime: Runtime;
  proxy: Proxy;
  actionsEnabled: boolean;
  deploysEnabled: boolean;
  codeAccess: boolean;
  collectorPaused: boolean;
  allowedTargets: string[];
} {
  const settings = isRecord(row.settings) ? row.settings : {};
  return {
    runtime: settings.runtime === "pm2" ? "pm2" : "docker",
    proxy:
      settings.proxy === "caddy" || settings.proxy === "nginx"
        ? settings.proxy
        : "none",
    // Each switch is on unless the owner turned it off (a real false).
    actionsEnabled: settings.actions_enabled !== false,
    deploysEnabled: settings.deploys_enabled !== false,
    codeAccess: settings.code_access !== false,
    // Paused only when the owner said so (a real true).
    collectorPaused: settings.collector_paused === true,
    allowedTargets: [
      ...strings(settings.containers),
      ...strings(settings.processes),
    ],
  };
}

/** The collector's report about the server, read defensively: anything that is not what it should be is "not reported". */
export function mapDetected(value: unknown): Detected | null {
  if (!isRecord(value)) return null;
  const proxies = ["caddy", "nginx", "none", "unknown"];
  const count = (v: unknown) =>
    typeof v === "number" && Number.isInteger(v) && v >= 0 ? v : null;
  const containers = count(value.monitored_containers);
  const processes = count(value.pm2_processes);
  if (
    typeof value.docker !== "boolean" ||
    typeof value.pm2 !== "boolean" ||
    containers === null ||
    processes === null
  )
    return null;
  if (typeof value.proxy !== "string" || !proxies.includes(value.proxy))
    return null;
  return {
    docker: value.docker,
    pm2: value.pm2,
    monitoredContainers: containers,
    pm2Processes: processes,
    proxy: value.proxy as Detected["proxy"],
    hints: strings(value.hints).slice(0, 5),
    seenAt: typeof value.seen_at === "string" ? value.seen_at : null,
  };
}

/**
 * The state shown for a site. Order matters:
 * not verified, then silent collector (Unknown, never Down), then the incidents the rule engine
 * opened. A single failed check is not "down" yet: the rule needs three in a row.
 */
export function deriveSiteStatus(
  row: SiteRow,
  status: StatusRow | undefined,
  open: IncidentRow[],
  now: number,
): SiteStatus {
  if (row.status !== "active") return "unverified";
  if (!status) return "unknown";
  if (now - Date.parse(status.updated_at) > COLLECTOR_SILENT_MS)
    return "unknown";
  if (open.some((i) => i.type === "site_down")) return "down";
  if (open.some((i) => i.type === "slow_response")) return "degraded";
  if (status.is_up === null) return "unknown";
  return "up";
}

/** The incident that explains the card: the critical one first, otherwise the oldest. */
export function pickIncident(open: IncidentRow[]): IncidentRow | undefined {
  const byAge = [...open].sort(
    (a, b) => Date.parse(a.opened_at) - Date.parse(b.opened_at),
  );
  return byAge.find((i) => i.severity === "critical") ?? byAge[0];
}

export function mapDiagnosis(value: unknown): Diagnosis | null {
  if (!isRecord(value)) return null;
  const confidence = value.confidence;
  const known: Confidence[] = ["high", "medium", "low", "unsure"];
  if (
    typeof confidence !== "string" ||
    !known.includes(confidence as Confidence)
  )
    return null;
  return {
    likelyCause:
      typeof value.likelyCause === "string" ? value.likelyCause : null,
    confidence: confidence as Confidence,
    evidenceCount:
      typeof value.evidenceCount === "number" ? value.evidenceCount : 0,
    // The details saved by the diagnose button (older diagnoses have only the three fields above).
    ...(typeof value.explanation === "string" && { explanation: value.explanation }),
    ...(Array.isArray(value.otherCauses) && {
      otherCauses: value.otherCauses.filter((c): c is string => typeof c === "string"),
    }),
    ...(typeof value.toolCalls === "number" && { toolCalls: value.toolCalls }),
    ...(typeof value.reply === "string" && { reply: value.reply }),
    ...(typeof value.runId === "string" && { runId: value.runId }),
    ...(typeof value.diagnosedAt === "string" && { diagnosedAt: value.diagnosedAt }),
  };
}

function summaryOf(row: IncidentRow): IncidentSummary {
  return {
    id: row.id,
    type: row.type as IncidentType,
    severity: row.severity === "critical" ? "critical" : "warning",
    title: row.title,
    openedAt: row.opened_at,
    diagnosis: mapDiagnosis(row.diagnosis),
  };
}

/** The latest certificate reading of a site: the collector checks it now and then and reports the days left. */
export type SslRow = {
  site_id?: string;
  ssl_days_left: number | null;
  collected_at: string;
};

/** When the certificate expires: the moment of the reading plus the days left (a negative number is already past). Null when not known. */
export function sslExpiresAt(reading: SslRow | undefined): string | null {
  if (
    !reading ||
    typeof reading.ssl_days_left !== "number" ||
    !Number.isFinite(reading.ssl_days_left)
  )
    return null;
  const at = Date.parse(reading.collected_at);
  return Number.isNaN(at)
    ? null
    : new Date(at + reading.ssl_days_left * 86_400_000).toISOString();
}

export function mapSite(
  row: SiteRow,
  status: StatusRow | undefined,
  open: IncidentRow[],
  now: number,
  ssl: string | null = null,
): Site {
  const settings = readSettings(row);
  const picked = pickIncident(open);
  const quiet =
    !status || now - Date.parse(status.updated_at) > COLLECTOR_SILENT_MS;

  return {
    id: row.id,
    name: row.name,
    hostname: row.hostname,
    url: row.url,
    ownership:
      row.status === "active"
        ? "active"
        : row.status === "suspended"
          ? "suspended"
          : "pending",
    detected: mapDetected(row.environment),
    status: deriveSiteStatus(row, status, open, now),
    lastSeenAt: status?.updated_at ?? null,
    runtime: settings.runtime,
    proxy: settings.proxy,
    actionsEnabled: settings.actionsEnabled,
    deploysEnabled: settings.deploysEnabled,
    codeAccess: settings.codeAccess,
    collectorPaused: settings.collectorPaused,
    latest: status
      ? {
          cpu: status.cpu_percent ?? 0,
          // The collector does not store these two in site_status; the charts have them.
          cpuSteal: null,
          cpuIowait: null,
          ram: status.ram_percent ?? 0,
          disk: status.disk_percent ?? 0,
          responseMs: status.response_time_ms,
          httpStatus: status.http_status,
        }
      : null,
    openIncidents: open.length,
    collector: { online: !quiet, lastReportAt: status?.updated_at ?? null },
    // Filled in on the site page (needs a 24 hour query).
    uptime24h: null,
    // The certificate from the collector's latest reading, the domain from the registry check that runs once a day.
    sslExpiresAt: ssl,
    domainExpiresAt:
      typeof row.domain_expires_at === "string" ? row.domain_expires_at : null,
    incident: picked ? summaryOf(picked) : null,
    allowedTargets: settings.allowedTargets,
  };
}

export function mapErrorLog(row: ErrorLogRow): ErrorLogEntry {
  const level = (row.level ?? "").toLowerCase();
  const isError =
    ["error", "critical", "fatal", "err"].includes(level) ||
    (row.http_status ?? 0) >= 500;
  return {
    at: row.occurred_at,
    level: isError ? "error" : "warning",
    source: row.container_name ?? row.source,
    // Already redacted by the collector. It is shown as text, never run or interpreted.
    message: row.message,
  };
}

export function mapSiteDetail(
  row: SiteRow,
  status: StatusRow | undefined,
  open: IncidentRow[],
  logs: ErrorLogRow[],
  challenge: { token: string } | null,
  uptime24h: number | null,
  now: number,
  services: ServiceRow[] = [],
  ssl: string | null = null,
): SiteDetail {
  return {
    ...mapSite(row, status, open, now, ssl),
    uptime24h,
    services: services.map(mapService),
    errorLogs: logs.map(mapErrorLog),
    verification: challenge
      ? {
          recordName: `_watchdog.${row.hostname}`,
          recordValue: `watchdog-verify=${challenge.token}`,
        }
      : null,
  };
}

// ---- the agent's answer

/** What `POST /agent/ask` answers (the parts the chat uses). */
export type RequestRow = {
  id: string;
  code: string;
  site_id: string;
  site_name: string;
  action: string;
  target: string;
  reason: string | null;
  minutes_left: number;
  expires_at: string;
};

export type AskResponse = {
  outcome: string;
  reply: string;
  confidence: string | null;
  /** Requests waiting for the owner that this answer is about. Older servers do not send it. */
  requests?: RequestRow[];
  steps: {
    index: number;
    type: string;
    summary: string;
    tool: string | null;
    duration_ms: number;
  }[];
};

const TOOL_TITLES: Record<string, string> = {
  get_status: "Checked the site status",
  get_container_status: "Checked the containers",
  get_metrics: "Read the metrics",
  get_error_logs: "Read the error logs",
  get_incidents: "Read the incidents",
  get_traffic: "Read the traffic",
  get_expiry: "Checked the certificate and domain expiry",
  get_security: "Checked security and package updates",
  get_runbooks: "Looked at how the app is deployed",
  read_code: "Read the code",
};

const OUTCOMES: AgentOutcome[] = [
  "answered",
  "unsure",
  "refused",
  "clarify",
  "report_limit",
  "action_proposed",
  "command",
  "step_limit",
  "budget",
  "error",
];
const ACTION_NAMES: CommandAction[] = [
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
];

/** Turn the API answer into what the chat shows. The "reply" step is skipped: it is the answer itself. */
export function mapAgentStep(
  step: AskResponse["steps"][number],
  at: string,
): TraceStep | null {
  if (step.type === "reply") return null;
  const kind: TraceStep["kind"] =
    step.type === "tool"
      ? "tool"
      : step.type === "approval"
        ? "approval"
        : "decision";
  const title =
    step.type === "tool"
      ? (step.tool && TOOL_TITLES[step.tool]) || step.tool || "Used a tool"
      : step.type === "intent"
        ? "Understood the question"
        : step.type === "rank"
          ? "Ranked the possible causes"
          : step.type === "gate"
            ? "Checked how sure it is"
            : step.type === "policy"
              ? "Checked the action rules"
              : step.type === "verify"
                ? "Checked the result"
                : step.type === "critic"
                  ? "Double-checked the answer"
                  : "Step";
  return { id: `step-${step.index}`, at, kind, title, detail: step.summary };
}

/** A request waiting for the owner. A row with an action this dashboard does not know is left out, never shown half understood. */
export function mapPendingRequest(row: RequestRow): PendingRequest | null {
  if (
    !row ||
    typeof row.id !== "string" ||
    !ACTION_NAMES.includes(row.action as CommandAction)
  )
    return null;
  return {
    id: row.id,
    code:
      typeof row.code === "string"
        ? row.code
        : row.id.replace(/-/g, "").slice(0, 6),
    siteId: row.site_id,
    siteName:
      typeof row.site_name === "string" ? row.site_name : "Unknown site",
    action: row.action as CommandAction,
    target: String(row.target),
    reason: typeof row.reason === "string" ? row.reason : null,
    minutesLeft:
      typeof row.minutes_left === "number"
        ? Math.max(0, Math.round(row.minutes_left))
        : 0,
    expiresAt: row.expires_at,
  };
}

export function mapAgentAnswer(response: AskResponse, at: string): ChatAnswer {
  const trace: TraceStep[] = [];
  for (const step of response.steps) {
    const mapped = mapAgentStep(step, at);
    if (mapped) trace.push(mapped);
  }
  const outcome = OUTCOMES.includes(response.outcome as AgentOutcome)
    ? (response.outcome as AgentOutcome)
    : "error";
  const requests = (Array.isArray(response.requests) ? response.requests : [])
    .map(mapPendingRequest)
    .filter((r): r is PendingRequest => r !== null);
  return {
    answer: response.reply,
    trace,
    requests,
    outcome,
    confidence:
      response.confidence === "high" || response.confidence === "medium"
        ? response.confidence
        : null,
  };
}

// ---- action requests and the audit log

export type CommandRow = {
  id: string;
  site_id: string;
  incident_id?: string | null;
  action: string;
  target: string;
  /** Only run_command and write_file carry anything here: the command, or the file and the change. */
  params?: Record<string, unknown> | null;
  /** pending, approved, running, done, failed, rejected or expired. */
  status: string;
  reason: string | null;
  requested_at: string;
  expires_at: string;
  decided_at?: string | null;
  decided_via?: string | null;
  decided_by?: string | null;
};

const COMMAND_STATUS: Record<string, CommandStatus> = {
  pending: "pending_approval",
  approved: "approved",
  running: "running",
  done: "succeeded",
  failed: "failed",
  rejected: "rejected",
  expired: "expired",
};

const ACTIONS: CommandAction[] = ACTION_NAMES;

/** An unknown status is shown as failed rather than as something waiting for an answer. */
export function commandStatus(status: string): CommandStatus {
  return COMMAND_STATUS[status] ?? "failed";
}

/** Exactly what a free-form request does, for the owner to read before approving: the command, or the file and the change. */
export function commandDetail(action: string, params: Record<string, unknown> | null | undefined): string | null {
  const p = params ?? {};
  const text = (key: string) => (typeof p[key] === "string" ? (p[key] as string) : "");
  if (action === "run_command") return text("command") ? `$ ${text("command")}` : null;
  if (action === "write_file") {
    if (!text("path")) return null;
    if ("old" in p) return `${text("path")}\n--- replace ---\n${text("old")}\n--- with ---\n${text("new")}`;
    return `${text("path")}\n--- new content ---\n${text("content")}`;
  }
  return null;
}

export function mapCommand(row: CommandRow, siteName: string): Command {
  return {
    id: row.id,
    siteId: row.site_id,
    siteName,
    incidentId: row.incident_id ?? null,
    // An action outside the four can never be approved (the database refuses it), so it cannot appear; this keeps the type honest.
    action: (ACTIONS.includes(row.action as CommandAction)
      ? row.action
      : "restart_container") as CommandAction,
    target: row.target,
    detail: commandDetail(row.action, row.params),
    status: commandStatus(row.status),
    reason: row.reason ?? "",
    requestedAt: row.requested_at,
    expiresAt: row.expires_at,
    decidedAt: row.decided_at ?? null,
    decidedBy: row.decided_by ? "Owner" : null,
    decidedVia:
      row.decided_via === "whatsapp"
        ? "whatsapp"
        : row.decided_via === "dashboard"
          ? "dashboard"
          : null,
  };
}

export type AuditRow = {
  id: number | string;
  site_id: string;
  created_at: string;
  event: string;
  /** agent, owner:<user id>, collector or system. */
  actor: string;
  details: unknown;
};

export function actorLabel(actor: string): string {
  if (actor.startsWith("owner:")) return "Owner";
  return (
    { agent: "Agent", collector: "Collector", system: "System" }[actor] ??
    "System"
  );
}

const text = (value: unknown): string =>
  typeof value === "string" ? value : "";

/** One sentence for the audit log, from the event and the details the API saved. */
export function mapAudit(row: AuditRow, siteName: string): AuditEntry {
  const d = isRecord(row.details) ? row.details : {};
  const what = d.action
    ? `${text(d.action).replace(/_/g, " ")} ${text(d.target)}`.trim()
    : "";
  const where = what ? `${what} on ${siteName}.` : `${siteName}.`;
  let event: string;
  let detail: string;
  switch (row.event) {
    case "proposed":
      event = "Asked for approval";
      detail = `${where} ${text(d.reason)}`;
      break;
    case "requested":
      event = "Requested an action";
      detail = where;
      break;
    case "approved":
      event = d.via === "whatsapp" ? "Approved via WhatsApp" : "Approved";
      detail = where;
      break;
    case "rejected":
      event = "Rejected";
      detail = where;
      break;
    case "refused":
      event = "Refused by the rules";
      detail = `${where} ${text(d.message) || text(d.code).replace(/_/g, " ")}`;
      break;
    case "started":
      event = "Action started";
      detail = where;
      break;
    case "succeeded":
      event = "Action finished";
      detail = `${where} ${text(d.output)}`;
      break;
    case "failed":
      event = "Action failed";
      detail = `${where} ${text(d.error) || text(d.reason)}`;
      break;
    case "expired":
      event = "Request expired";
      detail = `${where} Nobody answered in time, so nothing ran.`;
      break;
    case "settings_changed":
      event = "Settings changed";
      detail = `${siteName}: actions ${d.actions_enabled === true ? "on" : "off"}, allowed: ${Array.isArray(d.allowed_targets) && d.allowed_targets.length ? d.allowed_targets.join(", ") : "nothing"}.`;
      break;
    case "token_rotated":
      event = "Collector token replaced";
      detail = `${siteName}: the old token no longer works. Update COLLECTOR_TOKEN on the server.`;
      break;
    default:
      event = row.event
        .replace(/_/g, " ")
        .replace(/^./, (c) => c.toUpperCase());
      detail = where;
  }
  return {
    id: String(row.id),
    at: row.created_at,
    actor: actorLabel(row.actor),
    event,
    detail: detail.replace(/\s+/g, " ").trim(),
  };
}

// ---- verifying a domain

/** What `POST /sites/{id}/verify` answers. */
export type VerifyAnswer =
  | { verified: false; reason: string; txt_record_name: string }
  | { verified: true; collector_token?: string };

/**
 * The collector token from a verify answer, or an Error that says what to do next.
 * The token is only present the first time a site is verified.
 */
export function tokenFromVerify(answer: VerifyAnswer): string {
  if (!answer.verified) {
    if (answer.reason === "dns_lookup_failed") {
      throw new Error("The DNS lookup failed. Try again in a moment.");
    }
    throw new Error(
      `No TXT record found at ${answer.txt_record_name}. DNS can take a few minutes; try again shortly.`,
    );
  }
  if (!answer.collector_token)
    throw new Error("This site is already verified.");
  return answer.collector_token;
}

// ---- metrics

export function mapSeries(rows: SeriesRow[]): MetricPoint[] {
  return rows.map((r) => ({
    at: Date.parse(r.bucket),
    cpu: r.cpu,
    cpuSteal: r.cpu_steal,
    cpuIowait: r.cpu_iowait,
    ram: r.ram,
    disk: r.disk,
    responseMs: r.response_ms,
    // Only when the collector reads an access log; null otherwise.
    requestsPerMin: r.requests_per_min ?? null,
    topPathPerMin: r.top_path_per_min ?? null,
  }));
}

/** Uptime over the rows given, as a percentage, weighting each bucket by its number of checks. */
export function uptimePercent(rows: SeriesRow[]): number | null {
  let checked = 0;
  let up = 0;
  for (const r of rows) {
    if (r.up_ratio === null) continue;
    checked += r.samples;
    up += r.up_ratio * r.samples;
  }
  return checked === 0 ? null : Math.round((up / checked) * 10_000) / 100;
}

// ---- incidents

/** "limit_percent: 90, values_percent: 95, 96, 97" from the numbers the rule engine saved. */
function describeSeconds(seconds: number): string {
  if (seconds < 90) return `${Math.round(seconds)} s`;
  const minutes = Math.round(seconds / 60);
  return minutes < 90 ? `${minutes} min` : `${Math.round(minutes / 60)} h`;
}

/** One value of the saved evidence as words. A list of things (such as the containers that are down) never shows as "[object Object]". */
function describeValue(value: unknown): string {
  if (Array.isArray(value)) return value.map(describeValue).join(", ");
  if (isRecord(value)) {
    // A container or process: "staging-redis-1 (stopped for 12 min, 2 restarts)".
    if (typeof value.name === "string") {
      const facts = [
        typeof value.state === "string"
          ? `${value.state}${typeof value.for_seconds === "number" ? ` for ${describeSeconds(value.for_seconds)}` : ""}`
          : null,
        typeof value.restarts === "number"
          ? `${value.restarts} restart${value.restarts === 1 ? "" : "s"}`
          : null,
      ].filter((fact): fact is string => fact !== null);
      return facts.length > 0
        ? `${value.name} (${facts.join(", ")})`
        : value.name;
    }
    return Object.entries(value)
      .map(
        ([key, inner]) =>
          `${key.replace(/_/g, " ")} ${typeof inner === "object" && inner !== null ? JSON.stringify(inner).slice(0, 60) : String(inner)}`,
      )
      .join(" ");
  }
  return String(value);
}

export function describeEvidence(evidence: unknown): string {
  if (!isRecord(evidence) || Object.keys(evidence).length === 0)
    return "No details were saved.";
  return Object.entries(evidence)
    .map(([key, value]) => `${key.replace(/_/g, " ")}: ${describeValue(value)}`)
    .join("; ")
    .slice(0, 400);
}

export function mapIncident(row: IncidentRow, siteName: string): Incident {
  const steps: TraceStep[] = [
    {
      id: "rule",
      at: row.opened_at,
      kind: "observation",
      title: row.title,
      detail: describeEvidence(row.evidence),
    },
  ];
  return {
    id: row.id,
    siteId: row.site_id,
    siteName,
    type: row.type as IncidentType,
    severity: row.severity === "critical" ? "critical" : "warning",
    status: row.status === "resolved" ? "resolved" : "open",
    openedAt: row.opened_at,
    resolvedAt: row.resolved_at,
    summary: row.title,
    diagnosis: mapDiagnosis(row.diagnosis),
    steps,
    ...adviceFor(row.type, row.evidence),
  };
}

/** What the owner can do about each kind of attack WatchDog saw. WatchDog only advises: it never blocks addresses or changes a firewall. */
const ATTACK_ADVICE: Record<string, string> = {
  sql_injection: "SQL injection: make sure every database query uses parameters (placeholders), never text glued into the SQL. Check the pages in the examples first.",
  xss: "Cross-site scripting (XSS): escape what visitors type before showing it back (the search page in the examples), and add a Content-Security-Policy header.",
  path_traversal: "Path traversal: never build a file path from what a visitor sends; serve files only from one folder and refuse \"..\" in names.",
  command_injection: "Command injection: never pass what a visitor sends to a shell command; use a fixed list of allowed values.",
  sensitive_file: "Secret files asked for (.env, .git, backups): check that they cannot be downloaded (nginx: deny access to dot files and backups).",
  probe: "Pages that only attackers ask for: check that admin panels you do not use are not reachable.",
  scanner: "A vulnerability scanner is testing the site: if it is not yours, rate-limit or block it at your firewall or CDN (Cloudflare), and fix what it finds.",
  brute_force: "Password guessing: add a rate limit and a lockout after a few wrong passwords on the sign-in page, and turn on two-factor sign-in.",
  failed_logins: "Many refused sign-ins: add a rate limit on the sign-in page and check that no account is being taken over.",
};

function adviceFor(type: string, evidence: unknown): { advice?: string[] } {
  if (type !== "security_probe" || !isRecord(evidence)) return {};
  const kinds = isRecord(evidence.kinds) ? Object.keys(evidence.kinds) : [];
  const advice = kinds.map((k) => ATTACK_ADVICE[k]).filter((t): t is string => typeof t === "string");
  return advice.length ? { advice } : {};
}

// ---- people

export type PersonRow = {
  id: string;
  name: string;
  phone: string | null;
  role: string;
  verified: boolean;
  is_self: boolean;
  is_member: boolean;
};

export function mapPerson(row: PersonRow): Person {
  return {
    id: row.id,
    name: row.name,
    phone: row.phone ?? "",
    role: row.role === "owner" ? "owner" : "viewer",
    verified: row.verified === true,
    ...(row.is_self === true ? { isSelf: true } : {}),
    ...(row.is_member === true ? { isMember: true } : {}),
  };
}

// ---- alert settings

export type AiSettingsRow = {
  provider: AiProviderId;
  model: string;
  providers: {
    id: AiProviderId;
    label: string;
    models: string[];
    configured: boolean;
    key_env: string;
  }[];
};

export function mapAiSettings(row: AiSettingsRow): AiSettings {
  return {
    provider: row.provider,
    model: row.model,
    providers: (row.providers ?? []).map((p) => ({
      id: p.id,
      label: p.label,
      models: p.models ?? [],
      configured: p.configured === true,
      keyEnv: p.key_env,
    })),
  };
}

export type AlertSettingsRow = {
  approval_timeout_minutes: number;
  cpu_percent: number;
  ram_percent: number;
  disk_percent: number;
  slow_response_ms: number;
  quiet_hours: { enabled: boolean; from: string; to: string };
};

export function mapAlertSettings(row: AlertSettingsRow): AlertSettings {
  return {
    approvalTimeoutMinutes: row.approval_timeout_minutes,
    cpuPercent: row.cpu_percent,
    ramPercent: row.ram_percent,
    diskPercent: row.disk_percent,
    slowResponseMs: row.slow_response_ms,
    quietHours: {
      enabled: row.quiet_hours.enabled,
      from: row.quiet_hours.from,
      to: row.quiet_hours.to,
    },
  };
}

/** What is sent to the API. Every value is a whole number: a half filled field (NaN) is refused here, not sent as null. */
export function alertSettingsBody(next: AlertSettings): AlertSettingsRow {
  for (const [label, value] of [
    ["The approval time", next.approvalTimeoutMinutes],
    ["The CPU limit", next.cpuPercent],
    ["The memory limit", next.ramPercent],
    ["The disk limit", next.diskPercent],
    ["The slow reply limit", next.slowResponseMs],
  ] as const) {
    if (!Number.isInteger(value))
      throw new Error(`${label} must be a whole number.`);
  }
  return {
    approval_timeout_minutes: next.approvalTimeoutMinutes,
    cpu_percent: next.cpuPercent,
    ram_percent: next.ramPercent,
    disk_percent: next.diskPercent,
    slow_response_ms: next.slowResponseMs,
    quiet_hours: {
      enabled: next.quietHours.enabled,
      from: next.quietHours.from,
      to: next.quietHours.to,
    },
  };
}

// ---- a scan

export type ScanRow = {
  site_id: string;
  site_name: string;
  status: string;
  response_ms: number | null;
};

export function mapScan(row: ScanRow): ScanResult {
  const known = ["up", "down", "degraded", "unknown"] as const;
  return {
    siteId: row.site_id,
    siteName: row.site_name,
    status: (known as readonly string[]).includes(row.status)
      ? (row.status as ScanResult["status"])
      : "unknown",
    responseMs: typeof row.response_ms === "number" ? row.response_ms : null,
  };
}

/** A command row as the Agent runs page reads it (with its run, times and output). */
export type RunCommandRow = {
  id: string; run_id: string | null; action: string; target: string; params: Record<string, unknown> | null; status: string; reason: string | null;
  requested_at: string; decided_at: string | null; decided_via: string | null; started_at: string | null; finished_at: string | null;
  error: string | null; result: { output?: unknown } | null;
};
export const RUN_COMMAND_COLUMNS = "id,run_id,action,target,params,status,reason,requested_at,decided_at,decided_via,started_at,finished_at,error,result";

export function mapRunAction(c: RunCommandRow): RunAction {
  return {
    id: c.id, code: c.id.replace(/-/g, "").slice(0, 6), action: c.action, target: c.target, detail: commandDetail(c.action, c.params), status: commandStatus(c.status),
    reason: c.reason, requestedAt: c.requested_at, decidedAt: c.decided_at, decidedVia: c.decided_via === "whatsapp" || c.decided_via === "dashboard" ? c.decided_via : null,
    startedAt: c.started_at, finishedAt: c.finished_at, error: c.error,
    output: c.result && typeof c.result.output === "string" && c.result.output ? c.result.output : null,
  };
}
