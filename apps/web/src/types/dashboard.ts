/** Shapes the dashboard screens work with. The dummy data and the real API both return these. */

/**
 * Five states. "unknown" means the collector went quiet, so we cannot tell if the site is fine;
 * it is never shown as "down". "unverified" means the domain is not proven yet.
 */
export type SiteStatus = "up" | "down" | "degraded" | "unknown" | "unverified";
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
  /** The container's health check, when it has one. */
  health?: "healthy" | "unhealthy" | "starting" | null;
  /** The image a container runs, such as nginx:1.27. */
  image?: string | null;
};

export type ErrorLogEntry = {
  at: string;
  level: "error" | "warning";
  source: string;
  message: string;
};

export type Confidence = "high" | "medium" | "low" | "unsure";

/** What the agent thinks went wrong. `likelyCause` is null when the agent is unsure. */
export type Diagnosis = {
  likelyCause: string | null;
  confidence: Confidence;
  /** How many tool results the conclusion rests on. */
  evidenceCount: number;
  /** Why the agent thinks so (or, when unsure, why it would not name a cause). */
  explanation?: string | null;
  /** The other causes it weighed and ranked lower. */
  otherCauses?: string[];
  /** How many tools the agent called while investigating. */
  toolCalls?: number;
  /** The agent's full answer, in its own words. */
  reply?: string | null;
  /** The saved run with every step (null for a diagnosis from before runs were linked). */
  runId?: string | null;
  diagnosedAt?: string | null;
};

/** How an incident ended, worked out from what was saved: an action WatchDog ran, or the numbers coming back by themselves. */
export type IncidentRecovery = {
  /** "action": an approved action ran; "recovered": the readings went back under the limit; "unknown": nothing saved explains it. */
  how: "action" | "recovered" | "unknown";
  /** One plain sentence. */
  summary: string;
  /** The readings around the end: what was measured, before and after, and the limit. */
  readings: { label: string; before: string | null; after: string | null; limit: string | null }[];
};

/** The open incident shown on a Down or Degraded site. */
export type IncidentSummary = {
  id: string;
  type: IncidentType;
  severity: "critical" | "warning";
  /** One line from the rule that opened the incident. */
  title: string;
  openedAt: string;
  /** Null until the agent has looked at the incident. */
  diagnosis: Diagnosis | null;
};

export type Detected = {
  docker: boolean;
  pm2: boolean;
  /** Containers marked watchdog.monitor=true that are reported. */
  monitoredContainers: number;
  pm2Processes: number;
  proxy: "caddy" | "nginx" | "none" | "unknown";
  /** Things the collector could read but was not told to, in plain words. */
  hints: string[];
  seenAt: string | null;
};

export type Site = {
  id: string;
  name: string;
  hostname: string;
  url: string;
  /** Ownership: a site is "pending" until its DNS TXT record is verified. */
  /** suspended: it was verified once, but the DNS record that proves ownership is gone. Monitoring is paused. */
  ownership: "pending" | "active" | "suspended";
  /** What the collector found on the server (it looks at the machine and reports now and then). Null until it has reported. */
  detected: Detected | null;
  status: SiteStatus;
  lastSeenAt: string | null;
  runtime: Runtime;
  proxy: Proxy;
  /** Actions (restart, redeploy, rollback) are off until the owner turns them on. */
  actionsEnabled: boolean;
  /** A second switch, only for redeploy and rollback (they run the owner's own deploy command). Off until turned on. */
  deploysEnabled: boolean;
  /** The owner let the assistant READ the website's code and configuration (read only; secrets are never shown). */
  codeAccess: boolean;
  /** The owner paused the collector (to save database space): nothing it sends is stored until it is resumed. */
  collectorPaused: boolean;
  latest: LatestMetrics | null;
  openIncidents: number;
  /** The collector on the server. Offline means the site status is "unknown". */
  collector: { online: boolean; lastReportAt: string | null };
  /** Share of the last 24 hours the site answered, 0 to 100. */
  uptime24h: number | null;
  sslExpiresAt: string | null;
  domainExpiresAt: string | null;
  incident: IncidentSummary | null;
  /** Containers or processes an action may target. Anything else is refused. */
  allowedTargets: string[];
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
  /** A value is null when nothing was measured in that time slot. */
  cpu: number | null;
  cpuSteal: number | null;
  cpuIowait: number | null;
  ram: number | null;
  disk: number | null;
  responseMs: number | null;
  /** Requests per minute reaching the web server. Null when no access log is read. */
  requestsPerMin: number | null;
  /** Requests per minute to the single busiest path (one path taking most of them is how polling shows). */
  topPathPerMin: number | null;
};

export type TraceStep = {
  id: string;
  at: string;
  kind: "observation" | "tool" | "decision" | "approval";
  title: string;
  detail: string;
};

export type IncidentType = "site_down" | "high_cpu" | "high_memory" | "disk_pressure"
  | "slow_response"
  | "suspected_attack"
  | "error_spike"
  | "redundant_polling"
  | "container_crash"
  | "collector_offline"
  | "unreachable_outside"
  | "security_probe"
  | "log_alert"
  | "app_errors"
  | "outdated_packages"
  | "vulnerable_libraries"
  | "ssl_expiry"
  | "domain_expiry";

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
  /** Null until the agent has looked at the incident. */
  diagnosis: Diagnosis | null;
  /** Things the owner can do. The agent only advises; it never blocks or changes anything itself. */
  advice?: string[];
  steps: TraceStep[];
};

export type CommandAction =
  | "restart_container"
  | "restart_pm2_process"
  | "redeploy"
  | "rollback"
  | "stop_container"
  | "start_container"
  | "stop_pm2_process"
  | "start_pm2_process"
  | "run_command"
  | "write_file";

/** approved: waiting for the collector. running: the collector is doing it. */
export type CommandStatus = "pending_approval" | "approved" | "running" | "succeeded" | "failed" | "rejected" | "expired";

export type Command = {
  id: string;
  siteId: string;
  siteName: string;
  incidentId: string | null;
  action: CommandAction;
  target: string;
  /** For a command or a file change: exactly what runs or changes. */
  detail?: string | null;
  status: CommandStatus;
  reason: string;
  requestedAt: string;
  expiresAt: string;
  decidedAt: string | null;
  decidedBy: string | null;
  decidedVia: "dashboard" | "whatsapp" | null;
};

export type AuditEntry = {
  id: string;
  at: string;
  actor: string;
  event: string;
  detail: string;
};

export type AgentOutcome =
  | "answered"
  | "unsure"
  | "refused"
  | "clarify"
  | "report_limit"
  | "action_proposed"
  | "command"
  | "step_limit"
  | "budget"
  | "error";

/** A request for an action that waits for the owner: the chat shows it with an Approve and a Reject button, like WhatsApp would. */
export type PendingRequest = {
  id: string;
  /** The first characters of the id: what the owner can type, as in `approve a1b2c3`. */
  code: string;
  siteId: string;
  siteName: string;
  action: CommandAction;
  target: string;
  reason: string | null;
  minutesLeft: number;
  expiresAt: string;
};

/** One earlier message of the chat, sent with a question so a follow-up ("and the memory?") can be understood. */
export type ChatTurn = { role: "owner" | "assistant"; text: string };

/** The WhatsApp side of the account, as the server sees it. */
export type WhatsappPerson = {
  name: string;
  phone: string;
  kind: "owner" | "contact";
  verified: boolean;
  isSelf: boolean;
  /** Plain text can be sent to this number only while the 24 hour window is open (they wrote to us in the last 24 hours). */
  windowOpen: boolean;
  windowClosesAt: string | null;
};

export type WhatsappMessage = {
  id: string;
  direction: "in" | "out";
  phone: string;
  text: string | null;
  type: string;
  status: string | null;
  at: string;
};

export type WhatsappStatus = {
  canSend: boolean;
  canReceive: boolean;
  businessNumber: string | null;
  chatLink: string | null;
  /** Why the newest message WatchDog tried to send failed (for example a refused access token), or null when it went well. */
  lastProblem: string | null;
  people: WhatsappPerson[];
  messages: WhatsappMessage[];
};

/** The answer of the connection test: the access token and the phone number id checked with Meta, nothing sent. */
export type WhatsappCheck = { ok: boolean; problem: string | null };

/** One line of the saved conversations: a WhatsApp message (either way) or a question or answer of the dashboard chat. */
export type HistoryItem = {
  id: string;
  source: "whatsapp" | "dashboard";
  direction: "in" | "out";
  text: string | null;
  kind: string;
  status: string | null;
  phone: string | null;
  site: string | null;
  at: string;
};

export type HistoryPage = { items: HistoryItem[]; nextBefore: string | null };

/** One event of the story of an incident, oldest first: what opened it, what the agent did, what was asked, approved, run and how it ended. */
export type TimelineEvent = {
  id: string;
  at: string;
  kind: "opened" | "agent" | "requested" | "approved" | "rejected" | "expired" | "ran" | "failed" | "resolved";
  title: string;
  detail: string | null;
};

/** A known security problem in a library the website uses, from the public OSV database. */
export type LibraryProblem = { id: string; package: string; version: string; severity: "CRITICAL" | "HIGH" | "MEDIUM" | "LOW" | "UNKNOWN"; fixedIn: string | null; summary: string | null };

/** The website's own libraries (from its lock files) and what is known about them. `checkedAt` is null until the first check. */
export type SiteLibraries = { projects: string[]; count: number; truncated: boolean; checkedAt: string | null; reportedAt: string; problems: LibraryProblem[] };

/** A runbook the collector learned from the server: a name that can be asked for, and the commands it runs after an approval, in words. */
export type Runbook = { target: string; kind: "app" | "service"; actions: ("redeploy" | "rollback")[]; commands: Partial<Record<"redeploy" | "rollback", string[]>>; project: string };

/** How the app is deployed on the server and the runbooks learned from it. */
export type DeployProfile = {
  projects: { name: string; folder: string; services: string[]; git: { branch: string; commit: string; dirty: boolean } | null }[];
  runbooks: Runbook[];
  learnedAt: string;
};

/** What the collector last said is out of date on the server. */
export type ServerUpdates = {
  upgradable: number;
  security: number;
  restartNeeded: boolean;
  packages: string[];
  os: string | null;
  reportedAt: string;
};

export type ChatAnswer = {
  answer: string;
  trace: TraceStep[];
  /** The requests this answer is about (a proposal of the assistant, or the list `pending` gives). */
  requests?: PendingRequest[];
  /** How the run ended. Absent for the demo chat. */
  outcome?: AgentOutcome;
  /** How sure the agent is, only when it named a cause. */
  confidence?: "high" | "medium" | null;
};

/** Shown once, when a site is verified or its token is rotated. */
export type CollectorToken = { token: string };

/** The answer of an on-demand scan of one site. */
export type ScanResult = {
  siteId: string;
  siteName: string;
  status: Exclude<SiteStatus, "unverified">;
  responseMs: number | null;
};

export type Person = {
  id: string;
  name: string;
  /** WhatsApp number in international form. */
  phone: string;
  /** Owners can approve actions. Viewers only get alerts. */
  role: "owner" | "viewer";
  /** The number was confirmed with a code. Only verified owners can approve on WhatsApp. */
  verified: boolean;
  /** This person is the logged-in user (their number comes from their profile). */
  isSelf?: boolean;
  /** This person has a login of their own, so only they can change their number. */
  isMember?: boolean;
};

export type AlertSettings = {
  /** How long an approval request waits before it expires. */
  approvalTimeoutMinutes: number;
  cpuPercent: number;
  ramPercent: number;
  diskPercent: number;
  /** A site slower than this is "degraded". */
  slowResponseMs: number;
  quietHours: { enabled: boolean; from: string; to: string };
};

export type AiProviderId = "openai" | "anthropic";

/** One provider of the language model. `configured` is whether the server has its key (the key itself is never sent to the dashboard). */
export type AiProvider = { id: AiProviderId; label: string; models: string[]; configured: boolean; keyEnv: string };

/** Which provider and model the assistant uses for this account (WhatsApp and the chat), and the providers the server can use. */
export type AiSettings = { provider: AiProviderId; model: string; providers: AiProvider[] };

/** What is happening right now, for the Live Ops panel: the agent and its tools, the collector's jobs, actions and reports. */
export type LiveEventKind = "agent" | "tool" | "probe" | "command" | "collector";
export type LiveEventState = "running" | "waiting" | "done" | "failed";
export type LiveEvent = {
  id: string;
  at: string;
  kind: LiveEventKind;
  state: LiveEventState;
  title: string;
  detail: string;
  site: string | null;
  /** For a tool step: the agent run it belongs to, so its steps can be shown under it. */
  runId?: string | null;
  durationMs?: number | null;
};
/** One collector's heartbeat: when it last reported and the numbers it sent. */
export type CollectorBeat = { siteId: string; site: string; at: string | null; cpu: number | null; ram: number | null; responseMs: number | null; up: boolean | null };
export type LiveActivity = { events: LiveEvent[]; beats: CollectorBeat[] };

/** One step of an agent run, with the part of the agent that did it (a model role, or plain code). */
export type AgentRunStep = {
  index: number;
  type: string;
  /** Who did it: "Classifier", "Investigator", "Ranker", "Confidence gate", "Policy check", "Critic", "Reply writer"... */
  agent: string;
  /** "llm" for a model call, "code" for a check written in code, "tool" for a tool the investigator called. */
  by: "llm" | "code" | "tool" | "owner";
  tool: string | null;
  args: Record<string, unknown> | null;
  summary: string;
  durationMs: number | null;
  at: string;
};

/** The full record of one message: what was asked, every step, the answer, and what it cost. */
export type AgentRunRecord = {
  id: string;
  site: string | null;
  channel: "web" | "whatsapp" | "incident";
  input: string;
  reply: string | null;
  status: "running" | "completed" | "failed";
  outcome: string | null;
  error: string | null;
  promptTokens: number;
  completionTokens: number;
  costUsd: number;
  /** Which model answered (null for runs from before it was recorded, or when no model was used). */
  provider: AiProviderId | null;
  model: string | null;
  startedAt: string;
  finishedAt: string | null;
  steps: AgentRunStep[];
  /** The actions this message asked for (a restart, a command, a file change), with where each one is now. */
  actions: RunAction[];
};

/** One action asked for by a message, followed from the request to the result. */
export type RunAction = {
  id: string;
  code: string;
  action: string;
  target: string;
  /** Exactly what runs or changes (a command, a file change), when it is a free-form request. */
  detail: string | null;
  status: CommandStatus;
  reason: string | null;
  requestedAt: string;
  decidedAt: string | null;
  decidedVia: "dashboard" | "whatsapp" | null;
  startedAt: string | null;
  finishedAt: string | null;
  output: string | null;
  error: string | null;
};

/** One run's use of the language model, for the AI usage page. */
export type AiUsageRow = {
  at: string;
  provider: AiProviderId | null;
  model: string | null;
  channel: "web" | "whatsapp" | "incident";
  failed: boolean;
  promptTokens: number;
  completionTokens: number;
  costUsd: number;
};

/** The runs of the last `days` days, and the model the account uses now. */
export type AiUsage = { days: number; rows: AiUsageRow[]; current: { provider: AiProviderId; model: string } | null };

/** How much "clean the database" deletes. The login always stays. */
export type ClearLevel = "data" | "everything";
export type ClearResult = { level: ClearLevel; deleted: Record<string, number>; total: number; failed: string[] };
