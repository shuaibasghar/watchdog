/**
 * Dummy backend for the dashboard: an in-memory store that behaves like the future API.
 *
 * Nothing here is saved. A page reload brings back the starting data. When the real endpoints
 * exist, only `features/dashboard/hooks.ts` changes (it calls these functions today); the screens
 * and the types stay as they are.
 */
import type {
  AiProviderId,
  AiUsage,
  RunAction,
  AiSettings,
  AlertSettings,
  AuditEntry,
  ChatAnswer,
  ChatTurn,
  CollectorToken,
  Command,
  CommandAction,
  Incident,
  IncidentSummary,
  MetricPoint,
  MetricRange,
  Person,
  Proxy,
  Runtime,
  ScanResult,
  Site,
  SiteDetail,
  TraceStep,
  WhatsappStatus,
  WhatsappCheck,
  HistoryPage,
  ServerUpdates,
  DeployProfile,
  SiteLibraries,
  TimelineEvent,
  CollectorBeat,
  LiveActivity,
  LiveEvent,
  AgentRunRecord,
  AgentRunStep,
  ClearLevel,
  ClearResult,
  Diagnosis,
  IncidentRecovery,
} from "@/types/dashboard";
import { ALLOWED_ACTIONS } from "../allowed-actions";
import { roleOf } from "../agent-roles";
import { buildMetrics, type MetricProfile } from "./seed";

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;
const MAX_SITES = 8;
const COMMAND_LIFETIME_MS = 15 * MINUTE;
const sleep = (ms = 300) => new Promise((resolve) => setTimeout(resolve, ms));
const iso = (ms: number) => new Date(ms).toISOString();

type SiteRecord = SiteDetail & { profile: MetricProfile | null; verifyAttempts: number };

type State = {
  people: Person[];
  settings: AlertSettings;
  codes: Record<string, { code: string; expiresAt: number; sentAt: number; attempts: number }>;
  sites: SiteRecord[];
  incidents: Incident[];
  commands: Command[];
  audit: AuditEntry[];
  nextId: number;
};

let state: State | null = null;

function seedState(): State {
  const now = Date.now();
  const inDays = (days: number) => iso(now + days * DAY);

  const sites: SiteRecord[] = [
    {
      id: "site-shop",
      name: "Acme Shop",
      hostname: "shop.acme-traders.pk",
      url: "https://shop.acme-traders.pk",
      ownership: "active",
      detected: null,
      status: "up",
      lastSeenAt: iso(now - 12_000),
      runtime: "docker",
      proxy: "caddy",
      actionsEnabled: true,
      deploysEnabled: false,
      codeAccess: false,
      collectorPaused: false,
      latest: { cpu: 34, cpuSteal: 0.4, cpuIowait: 1.2, ram: 61, disk: 58, responseMs: 182, httpStatus: 200 },
      openIncidents: 0,
      collector: { online: true, lastReportAt: iso(now - 12_000) },
      uptime24h: 99.98,
      sslExpiresAt: inDays(61),
      domainExpiresAt: inDays(210),
      incident: null,
      allowedTargets: ["acme-web", "acme-worker"],
      services: [
        { name: "acme-web", kind: "container", state: "running", uptimeSeconds: 3 * 86400 + 4000, restarts: 0, image: "acme/web:2.4.1" },
        { name: "acme-worker", kind: "container", state: "running", uptimeSeconds: 2 * 86400, restarts: 1, image: "acme/worker:2.4.1" },
        { name: "redis", kind: "container", state: "running", uptimeSeconds: 9 * 86400, restarts: 0, image: "redis:7-alpine" },
      ],
      errorLogs: [
        { at: iso(now - 12 * MINUTE), level: "error", source: "caddy", message: "dial tcp 172.18.0.4:3000: connect: connection refused" },
        { at: iso(now - 30 * MINUTE), level: "error", source: "acme-web", message: "request to payments failed: Authorization: Bearer [redacted] was rejected (401)" },
        { at: iso(now - 47 * MINUTE), level: "warning", source: "acme-web", message: "slow query: SELECT * FROM orders took 1840 ms" },
        { at: iso(now - 3 * HOUR), level: "warning", source: "acme-worker", message: "retrying job email:send (attempt 2 of 5)" },
      ],
      verification: null,
      profile: { seed: 11, cpu: 34, ram: 61, disk: 58, responseMs: 180, rps: 14, spikeForMinutes: 9 },
      verifyAttempts: 0,
    },
    {
      id: "site-api",
      name: "Acme API",
      hostname: "api.acme-traders.pk",
      url: "https://api.acme-traders.pk",
      ownership: "active",
      detected: null,
      status: "down",
      lastSeenAt: iso(now - 15_000),
      runtime: "pm2",
      proxy: "nginx",
      actionsEnabled: true,
      deploysEnabled: false,
      codeAccess: false,
      collectorPaused: false,
      latest: { cpu: 7, cpuSteal: 0.1, cpuIowait: 0.3, ram: 48, disk: 71, responseMs: null, httpStatus: null },
      openIncidents: 1,
      collector: { online: true, lastReportAt: iso(now - 15_000) },
      uptime24h: 98.75,
      sslExpiresAt: inDays(33),
      domainExpiresAt: inDays(12),
      incident: null,
      allowedTargets: ["acme-api"],
      services: [{ name: "acme-api", kind: "pm2", state: "stopped", uptimeSeconds: 0, restarts: 14 }],
      errorLogs: [
        { at: iso(now - 14 * MINUTE), level: "error", source: "nginx", message: "connect() failed (111: Connection refused) while connecting to upstream 127.0.0.1:4000" },
        { at: iso(now - 15 * MINUTE), level: "error", source: "pm2", message: "acme-api: process exited with code 1 (out of memory)" },
      ],
      verification: null,
      profile: { seed: 22, cpu: 12, ram: 48, disk: 71, responseMs: 240, rps: 6, downForMinutes: 14 },
      verifyAttempts: 0,
    },
    {
      id: "site-docs",
      name: "Acme Docs",
      hostname: "docs.acme-traders.pk",
      url: "https://docs.acme-traders.pk",
      ownership: "active",
      detected: null,
      status: "degraded",
      lastSeenAt: iso(now - 8_000),
      runtime: "docker",
      proxy: "caddy",
      actionsEnabled: false,
      deploysEnabled: false,
      codeAccess: false,
      collectorPaused: false,
      latest: { cpu: 52, cpuSteal: 6.5, cpuIowait: 9.8, ram: 74, disk: 49, responseMs: 2410, httpStatus: 200 },
      openIncidents: 1,
      collector: { online: true, lastReportAt: iso(now - 8_000) },
      uptime24h: 99.4,
      sslExpiresAt: inDays(10),
      domainExpiresAt: inDays(300),
      incident: null,
      allowedTargets: ["docs-app"],
      services: [
        { name: "docs-app", kind: "container", state: "running", uptimeSeconds: 6 * 86400, restarts: 0 },
        { name: "docs-search", kind: "container", state: "running", uptimeSeconds: 6 * 86400, restarts: 2 },
      ],
      errorLogs: [{ at: iso(now - 22 * MINUTE), level: "warning", source: "docs-app", message: "upstream docs-search answered in 2100 ms" }],
      verification: null,
      profile: { seed: 33, cpu: 52, ram: 74, disk: 49, responseMs: 2300, rps: 4 },
      verifyAttempts: 0,
    },
    {
      id: "site-staging",
      name: "Acme Staging",
      hostname: "staging.acme-traders.pk",
      url: "https://staging.acme-traders.pk",
      ownership: "active",
      detected: null,
      status: "unknown",
      lastSeenAt: iso(now - 9 * MINUTE),
      runtime: "pm2",
      proxy: "nginx",
      actionsEnabled: false,
      deploysEnabled: false,
      codeAccess: false,
      collectorPaused: false,
      latest: { cpu: 18, cpuSteal: 0.2, cpuIowait: 0.5, ram: 39, disk: 33, responseMs: 210, httpStatus: 200 },
      openIncidents: 0,
      collector: { online: false, lastReportAt: iso(now - 9 * MINUTE) },
      uptime24h: 96.2,
      sslExpiresAt: inDays(80),
      domainExpiresAt: inDays(210),
      incident: null,
      allowedTargets: ["staging-api"],
      services: [{ name: "staging-api", kind: "pm2", state: "running", uptimeSeconds: 86400, restarts: 3 }],
      errorLogs: [],
      verification: null,
      profile: { seed: 44, cpu: 18, ram: 39, disk: 33, responseMs: 210, rps: 1 },
      verifyAttempts: 0,
    },
    {
      id: "site-blog",
      name: "Acme Blog",
      hostname: "blog.acme-traders.pk",
      url: "https://blog.acme-traders.pk",
      ownership: "pending",
      detected: null,
      status: "unverified",
      lastSeenAt: null,
      runtime: "docker",
      proxy: "none",
      actionsEnabled: false,
      deploysEnabled: false,
      codeAccess: false,
      collectorPaused: false,
      latest: null,
      openIncidents: 0,
      collector: { online: false, lastReportAt: null },
      uptime24h: null,
      sslExpiresAt: null,
      domainExpiresAt: null,
      incident: null,
      allowedTargets: [],
      services: [],
      errorLogs: [],
      verification: { recordName: "_watchdog.blog.acme-traders.pk", recordValue: "watchdog-verify=7f3c9a1e5b2d4086a9c1e3f5d7b92a40" },
      profile: null,
      verifyAttempts: 0,
    },
  ];

  const downSteps: TraceStep[] = [
    { id: "t1", at: iso(now - 14 * MINUTE), kind: "observation", title: "Site stopped answering", detail: "3 checks in a row returned no response from https://api.acme-traders.pk." },
    { id: "t2", at: iso(now - 14 * MINUTE + 30_000), kind: "tool", title: "Read the process list", detail: "pm2 shows acme-api as stopped, 14 restarts. The last exit was an out of memory error." },
    { id: "t3", at: iso(now - 14 * MINUTE + 45_000), kind: "tool", title: "Read the proxy log", detail: "nginx reports connection refused to the upstream on port 4000." },
    { id: "t4", at: iso(now - 13 * MINUTE), kind: "tool", title: "Read memory history", detail: "Memory was 48% overall, so the crash happened inside this one process." },
    { id: "t5", at: iso(now - 13 * MINUTE + 20_000), kind: "decision", title: "Proposed a restart", detail: "Restarting only the acme-api process is the smallest safe fix." },
    { id: "t6", at: iso(now - 13 * MINUTE + 25_000), kind: "approval", title: "Waiting for the owner", detail: "Approval was requested. Nothing runs until it is approved." },
  ];

  const incidents: Incident[] = [
    {
      id: "inc-1",
      siteId: "site-api",
      siteName: "Acme API",
      type: "site_down",
      severity: "critical",
      status: "open",
      openedAt: iso(now - 14 * MINUTE),
      resolvedAt: null,
      summary: "The API is not answering. The acme-api process crashed with an out of memory error.",
      diagnosis: { likelyCause: "container crashed (out of memory)", confidence: "high", evidenceCount: 3 },
      steps: downSteps,
    },
    {
      id: "inc-4",
      siteId: "site-docs",
      siteName: "Acme Docs",
      type: "slow_response",
      severity: "warning",
      status: "open",
      openedAt: iso(now - 26 * MINUTE),
      resolvedAt: null,
      summary: "Pages take about 2.4 seconds to load, normally under 400 ms. The agent could not find one clear cause.",
      diagnosis: { likelyCause: null, confidence: "unsure", evidenceCount: 4 },
      steps: [
        { id: "t1", at: iso(now - 26 * MINUTE), kind: "observation", title: "Response time is 6 times higher", detail: "Median 2.3 s over 10 minutes. The site still answers with HTTP 200." },
        { id: "t2", at: iso(now - 25 * MINUTE), kind: "tool", title: "Read CPU details", detail: "CPU 52%, steal 6.5%, I/O wait 9.8%. Both are higher than usual but not extreme." },
        { id: "t3", at: iso(now - 25 * MINUTE + 20_000), kind: "tool", title: "Read container stats", detail: "docs-search restarted twice this week. Nothing odd right now." },
        { id: "t4", at: iso(now - 24 * MINUTE), kind: "tool", title: "Read the proxy log", detail: "Slow requests mostly go to /search, but a few others are slow too." },
        { id: "t5", at: iso(now - 24 * MINUTE + 30_000), kind: "tool", title: "Compared with last week", detail: "Load looks the same as last week, when the site was fast." },
        { id: "t6", at: iso(now - 23 * MINUTE), kind: "decision", title: "Not sure about the cause", detail: "Several things could explain it (a noisy neighbour on the host, the search service, disk waits). No action is proposed, because a restart might not help." },
      ],
    },
    {
      id: "inc-5",
      siteId: "site-shop",
      siteName: "Acme Shop",
      type: "suspected_attack",
      severity: "warning",
      status: "open",
      openedAt: iso(now - 9 * MINUTE),
      resolvedAt: null,
      summary: "Traffic jumped to about 12 times normal. Most requests come from 3 addresses and hit /login. The site still answers, but slower.",
      diagnosis: { likelyCause: "traffic spike: 80% of requests from 3 IPs on /login (brute force or abuse)", confidence: "medium", evidenceCount: 5 },
      advice: [
        "Put the site behind Cloudflare and turn on Under Attack mode.",
        "Add a rate limit for /login in Caddy (for example 10 requests a minute per IP).",
        "If traffic is also eating your bandwidth, tell your hosting provider.",
        "WatchDog does not block addresses itself. If you want to block them, do it in your firewall.",
      ],
      steps: [
        { id: "t1", at: iso(now - 9 * MINUTE), kind: "observation", title: "Requests per second jumped", detail: "From about 14 to about 170 within 2 minutes. Response time rose from 180 ms to 700 ms." },
        { id: "t2", at: iso(now - 9 * MINUTE + 20_000), kind: "tool", title: "Read the access log summary", detail: "3 addresses sent 80% of the requests. Almost all went to POST /login." },
        { id: "t3", at: iso(now - 8 * MINUTE), kind: "tool", title: "Read status codes", detail: "Many 401 answers (wrong passwords) and a few 429 from the app rate limiter." },
        { id: "t4", at: iso(now - 8 * MINUTE + 30_000), kind: "tool", title: "Compared with last week", detail: "No campaign or deploy explains it. Traffic at this hour is normally flat." },
        { id: "t5", at: iso(now - 7 * MINUTE), kind: "tool", title: "Checked CPU and network", detail: "CPU rose to 56%. Network is far from full, so this is not a flood that saturates the link." },
        { id: "t6", at: iso(now - 7 * MINUTE + 30_000), kind: "decision", title: "Advice only", detail: "Medium confidence. This could also be a script run by a partner, so no action is proposed. The owner was told what to do." },
      ],
    },
    {
      id: "inc-2",
      siteId: "site-shop",
      siteName: "Acme Shop",
      type: "high_cpu",
      severity: "warning",
      status: "resolved",
      openedAt: iso(now - 2 * DAY - HOUR),
      resolvedAt: iso(now - 2 * DAY - HOUR + 25 * MINUTE),
      summary: "CPU stayed above 90% for 10 minutes because the worker got stuck in a loop. A restart fixed it.",
      diagnosis: { likelyCause: "worker stuck in a loop", confidence: "high", evidenceCount: 2 },
      steps: [
        { id: "t1", at: iso(now - 2 * DAY - HOUR), kind: "observation", title: "CPU above 90%", detail: "Average 94% over 10 minutes. Steal time was low, so the load came from inside the server." },
        { id: "t2", at: iso(now - 2 * DAY - 55 * MINUTE), kind: "tool", title: "Found the busy container", detail: "acme-worker used 88% of the CPU. The other containers were normal." },
        { id: "t3", at: iso(now - 2 * DAY - 50 * MINUTE), kind: "approval", title: "Owner approved a restart", detail: "restart_container acme-worker was approved on WhatsApp." },
        { id: "t4", at: iso(now - 2 * DAY - 35 * MINUTE), kind: "observation", title: "Back to normal", detail: "CPU dropped to 31% and the incident was closed." },
      ],
    },
    {
      id: "inc-3",
      siteId: "site-shop",
      siteName: "Acme Shop",
      type: "disk_pressure",
      severity: "warning",
      status: "resolved",
      openedAt: iso(now - 5 * DAY),
      resolvedAt: iso(now - 5 * DAY + 3 * HOUR),
      summary: "Disk passed 90% because old container logs were never rotated. The owner cleaned them up.",
      diagnosis: { likelyCause: "container logs were never rotated", confidence: "medium", evidenceCount: 2 },
      steps: [
        { id: "t1", at: iso(now - 5 * DAY), kind: "observation", title: "Disk at 91%", detail: "It grew 6% in two days. No action in the allowed list can free disk space, so the owner was told." },
        { id: "t2", at: iso(now - 5 * DAY + 3 * HOUR), kind: "observation", title: "Disk back at 58%", detail: "The owner cleaned the logs by hand. Incident closed." },
      ],
    },
  ];

  const commands: Command[] = [
    {
      id: "cmd-1",
      siteId: "site-api",
      siteName: "Acme API",
      incidentId: "inc-1",
      action: "restart_pm2_process",
      target: "acme-api",
      status: "pending_approval",
      reason: "The process crashed (out of memory) and is stopped. Restarting only this process brings the API back.",
      requestedAt: iso(now - 6 * MINUTE),
      expiresAt: iso(now + COMMAND_LIFETIME_MS - 6 * MINUTE),
      decidedAt: null,
      decidedBy: null,
      decidedVia: null,
    },
    {
      id: "cmd-2",
      siteId: "site-shop",
      siteName: "Acme Shop",
      incidentId: "inc-2",
      action: "restart_container",
      target: "acme-worker",
      status: "succeeded",
      reason: "The worker was using 88% CPU in a loop.",
      requestedAt: iso(now - 2 * DAY - 52 * MINUTE),
      expiresAt: iso(now - 2 * DAY - 37 * MINUTE),
      decidedAt: iso(now - 2 * DAY - 50 * MINUTE),
      decidedBy: "Owner",
      decidedVia: "whatsapp",
    },
    {
      id: "cmd-3",
      siteId: "site-shop",
      siteName: "Acme Shop",
      incidentId: null,
      action: "rollback",
      target: "acme-web",
      status: "rejected",
      reason: "Error rate rose after the last deploy.",
      requestedAt: iso(now - 4 * DAY),
      expiresAt: iso(now - 4 * DAY + COMMAND_LIFETIME_MS),
      decidedAt: iso(now - 4 * DAY + 4 * MINUTE),
      decidedBy: "Owner",
      decidedVia: "dashboard",
    },
    {
      id: "cmd-4",
      siteId: "site-shop",
      siteName: "Acme Shop",
      incidentId: null,
      action: "redeploy",
      target: "acme-web",
      status: "expired",
      reason: "A new image was pushed and the site was still on the old version.",
      requestedAt: iso(now - 3 * HOUR),
      expiresAt: iso(now - 3 * HOUR + COMMAND_LIFETIME_MS),
      decidedAt: null,
      decidedBy: null,
      decidedVia: null,
    },
  ];

  const audit: AuditEntry[] = [
    { id: "aud-a1", at: iso(now - 7 * MINUTE + 30_000), actor: "Agent", event: "Suspected attack on Acme Shop", detail: "Advice sent on WhatsApp. No action was taken or proposed." },
    { id: "aud-a2", at: iso(now - 3 * HOUR + COMMAND_LIFETIME_MS), actor: "System", event: "Request expired", detail: "redeploy acme-web on Acme Shop. Nobody answered in time, so nothing ran." },
    { id: "aud-0", at: iso(now - 6 * MINUTE), actor: "Agent", event: "Asked for approval", detail: "Restart acme-api process on Acme API." },
    { id: "aud-1", at: iso(now - 9 * DAY), actor: "Owner", event: "Site added", detail: "shop.acme-traders.pk ownership verified with a DNS TXT record." },
    { id: "aud-2", at: iso(now - 9 * DAY + MINUTE), actor: "Owner", event: "Actions turned on", detail: "Acme Shop: restart, redeploy and rollback may be requested." },
    { id: "aud-3", at: iso(now - 4 * DAY + 4 * MINUTE), actor: "Owner (dashboard)", event: "Rejected", detail: "rollback acme-web on Acme Shop." },
    { id: "aud-4", at: iso(now - 2 * DAY - 50 * MINUTE), actor: "Owner (WhatsApp)", event: "Approved via WhatsApp", detail: "restart_container acme-worker on Acme Shop." },
    { id: "aud-5", at: iso(now - 2 * DAY - 45 * MINUTE), actor: "Agent", event: "Restarted acme-worker (verified OK)", detail: "CPU dropped from 94% to 31% afterwards." },
  ];

  const people: Person[] = [
    { id: "p-1", name: "You", phone: "+923001234567", role: "owner", verified: true, isSelf: true },
    { id: "p-2", name: "Hamza (ops)", phone: "+923331234567", role: "viewer", verified: true },
  ];

  const settings: AlertSettings = {
    approvalTimeoutMinutes: 15,
    cpuPercent: 90,
    ramPercent: 90,
    diskPercent: 90,
    slowResponseMs: 1500,
    quietHours: { enabled: false, from: "23:00", to: "07:00" },
  };

  return { codes: {}, sites, incidents, commands, audit, people, settings, nextId: 10 };
}

function db(): State {
  state ??= seedState();
  return state;
}

function openIncidentCount(siteId: string): number {
  return db().incidents.filter((i) => i.siteId === siteId && i.status === "open").length;
}

/** The open incident that explains a site that is Down or Degraded (the critical one first). */
function summaryFor(siteId: string): IncidentSummary | null {
  const open = db().incidents.filter((i) => i.siteId === siteId && i.status === "open");
  const incident = open.find((i) => i.severity === "critical") ?? open[0];
  if (!incident) return null;
  return { id: incident.id, type: incident.type, severity: incident.severity, title: incident.summary, openedAt: incident.openedAt, diagnosis: incident.diagnosis };
}

function toDetail(record: SiteRecord): SiteDetail {
  // Copy only the public fields; `profile` and `verifyAttempts` stay inside the dummy store.
  return {
    id: record.id,
    name: record.name,
    hostname: record.hostname,
    url: record.url,
    ownership: record.ownership,
    detected: record.detected,
    status: record.status,
    lastSeenAt: record.lastSeenAt,
    runtime: record.runtime,
    proxy: record.proxy,
    actionsEnabled: record.actionsEnabled,
    deploysEnabled: record.deploysEnabled,
    codeAccess: record.codeAccess,
    collectorPaused: record.collectorPaused,
    latest: record.latest,
    openIncidents: openIncidentCount(record.id),
    collector: record.collector,
    uptime24h: record.uptime24h,
    sslExpiresAt: record.sslExpiresAt,
    domainExpiresAt: record.domainExpiresAt,
    incident: summaryFor(record.id),
    allowedTargets: record.allowedTargets,
    services: record.services,
    errorLogs: record.errorLogs,
    verification: record.verification,
  };
}

function toSite(record: SiteRecord): Site {
  const detail = toDetail(record);
  return {
    id: detail.id,
    name: detail.name,
    hostname: detail.hostname,
    url: detail.url,
    ownership: detail.ownership,
    detected: detail.detected,
    status: detail.status,
    lastSeenAt: detail.lastSeenAt,
    runtime: detail.runtime,
    proxy: detail.proxy,
    actionsEnabled: detail.actionsEnabled,
    deploysEnabled: detail.deploysEnabled,
    codeAccess: detail.codeAccess,
    collectorPaused: detail.collectorPaused,
    latest: detail.latest,
    openIncidents: detail.openIncidents,
    collector: detail.collector,
    uptime24h: detail.uptime24h,
    sslExpiresAt: detail.sslExpiresAt,
    domainExpiresAt: detail.domainExpiresAt,
    incident: detail.incident,
    allowedTargets: detail.allowedTargets,
  };
}

function find(siteId: string): SiteRecord {
  const record = db().sites.find((s) => s.id === siteId);
  if (!record) throw new Error("Site not found");
  return record;
}

function newId(prefix: string): string {
  return `${prefix}-${db().nextId++}`;
}

function log(actor: string, event: string, detail: string) {
  db().audit.unshift({ id: newId("aud"), at: iso(Date.now()), actor, event, detail });
}

/** Commands that waited longer than their lifetime can no longer be approved. */
function expireCommands() {
  const now = Date.now();
  for (const command of db().commands) {
    if (command.status === "pending_approval" && Date.parse(command.expiresAt) <= now) {
      command.status = "expired";
    }
  }
}

function randomToken(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(24));
  return "wd_" + Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

/** "https://Shop.Example.com/path" -> "shop.example.com". Throws a readable message if it is not a domain. */
export function normalizeHostname(raw: string): string {
  let value = raw.trim().toLowerCase().replace(/^[a-z]+:\/\//, "");
  value = value.split(/[/?#]/)[0].replace(/\.$/, "");
  if (value.includes("@") || value.includes(":")) throw new Error("Enter only the domain, like shop.example.com");
  const label = "[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?";
  if (value.length > 253 || !new RegExp(`^(${label}\\.)+[a-z]{2,63}$`).test(value)) {
    throw new Error("That does not look like a domain name, for example shop.example.com");
  }
  return value;
}

const PHONE_RE = /^\+[1-9][0-9]{7,14}$/;

// ---- reads

export async function listSites(): Promise<Site[]> {
  await sleep();
  return db().sites.map(toSite);
}

export async function getSite(siteId: string): Promise<SiteDetail> {
  await sleep();
  return toDetail(find(siteId));
}

export async function getMetrics(siteId: string, range: MetricRange): Promise<MetricPoint[]> {
  await sleep(200);
  const record = find(siteId);
  return record.profile ? buildMetrics(record.profile, range, Date.now()) : [];
}

export async function listIncidents(): Promise<Incident[]> {
  await sleep();
  return [...db().incidents].sort((a, b) => Date.parse(b.openedAt) - Date.parse(a.openedAt));
}

export async function getIncident(incidentId: string): Promise<Incident> {
  await sleep();
  const incident = db().incidents.find((i) => i.id === incidentId);
  if (!incident) throw new Error("Incident not found");
  return incident;
}

export async function listCommands(): Promise<Command[]> {
  await sleep();
  expireCommands();
  return [...db().commands].sort((a, b) => Date.parse(b.requestedAt) - Date.parse(a.requestedAt));
}

export async function listAudit(): Promise<AuditEntry[]> {
  await sleep();
  return [...db().audit].sort((a, b) => Date.parse(b.at) - Date.parse(a.at));
}

// The demo has a key for OpenAI only, like a server that was set up with just OPENAI_API_KEY.
let demoAi: { provider: AiProviderId; model: string } = { provider: "openai", model: "gpt-4o-mini" };
const demoProviders: AiSettings["providers"] = [
  { id: "openai", label: "OpenAI", models: ["gpt-4o-mini", "gpt-4o", "gpt-4.1-nano", "gpt-4.1-mini", "gpt-4.1"], configured: true, keyEnv: "OPENAI_API_KEY" },
  { id: "anthropic", label: "Anthropic (Claude)", models: ["claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5", "claude-fable-5-2"], configured: false, keyEnv: "ANTHROPIC_API_KEY" },
];

export async function getAiSettings(): Promise<AiSettings> {
  await sleep(200);
  return { ...demoAi, providers: structuredClone(demoProviders) };
}

export async function saveAiSettings(provider: AiProviderId, model: string): Promise<AiSettings> {
  await sleep(300);
  const name = model.trim();
  if (!/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,79}$/.test(name)) throw new Error("The model name can only have letters, digits and . _ : / - (up to 80 characters).");
  const chosen = demoProviders.find((p) => p.id === provider);
  if (!chosen?.configured) throw new Error(`${chosen?.keyEnv ?? "The key"} is not set on the server, so ${chosen?.label ?? "that provider"} cannot be used yet.`);
  demoAi = { provider, model: name };
  return { ...demoAi, providers: structuredClone(demoProviders) };
}

export async function getSettings(): Promise<AlertSettings> {
  await sleep(200);
  return structuredClone(db().settings);
}

export async function listPeople(): Promise<Person[]> {
  await sleep(200);
  return structuredClone(db().people);
}

// ---- writes

export async function decideCommand(
  commandId: string,
  decision: "approve" | "reject",
  via: "dashboard" | "whatsapp" = "dashboard",
): Promise<Command> {
  await sleep(500);
  expireCommands();
  const command = db().commands.find((c) => c.id === commandId);
  if (!command) throw new Error("Command not found");
  if (command.status === "expired") throw new Error("This request expired. Ask again if it is still needed.");
  if (command.status !== "pending_approval") throw new Error("This request was already decided.");

  if (via === "whatsapp" && !db().people.some((p) => p.isSelf && p.verified)) {
    throw new Error("Your WhatsApp number is not verified yet. Verify it in Settings first.");
  }
  const site = find(command.siteId);
  if (decision === "approve" && !site.actionsEnabled) {
    throw new Error("Actions are turned off for this site. Turn them on in Settings first.");
  }

  command.decidedAt = iso(Date.now());
  command.decidedBy = "Owner";
  command.decidedVia = via;
  const where = via === "whatsapp" ? "WhatsApp" : "dashboard";
  log(`Owner (${where})`, decision === "approve" ? (via === "whatsapp" ? "Approved via WhatsApp" : "Approved") : "Rejected", `${command.action} ${command.target} on ${command.siteName}.`);

  if (decision === "reject") {
    command.status = "rejected";
    return command;
  }

  // The dummy collector "runs" the action at once and the target comes back.
  command.status = "succeeded";
  site.services = site.services.map((s) =>
    s.name === command.target ? { ...s, state: "running", uptimeSeconds: 3, restarts: s.restarts + 1 } : s,
  );
  log("Agent", `Ran ${command.action} on ${command.target} (verified OK)`, `${command.siteName}: it is running again.`);
  if (command.incidentId) {
    const incident = db().incidents.find((i) => i.id === command.incidentId);
    if (incident && incident.status === "open") {
      incident.status = "resolved";
      incident.resolvedAt = iso(Date.now());
      incident.steps.push({ id: newId("t"), at: iso(Date.now()), kind: "observation", title: "Back to normal", detail: "The site answers again. Incident closed." });
    }
    site.status = "up";
    site.latest = site.latest && { ...site.latest, responseMs: 210, httpStatus: 200 };
    site.collector = { online: true, lastReportAt: iso(Date.now()) };
    if (site.profile) site.profile = { ...site.profile, downForMinutes: undefined };
  }
  return command;
}

/**
 * Ask for an action from the dashboard. This only creates an approval request: nothing runs
 * until someone approves it, exactly like a request the agent makes.
 */
export async function requestAction(siteId: string, action: CommandAction, target: string): Promise<Command> {
  await sleep(400);
  expireCommands();
  const site = find(siteId);
  if (site.ownership !== "active") throw new Error("Verify the domain first.");
  if (!site.actionsEnabled) throw new Error("Actions are turned off for this site. Turn them on in Settings first.");
  if (!ALLOWED_ACTIONS.includes(action)) throw new Error("That action is not allowed.");
  if ((action === "redeploy" || action === "rollback") && !site.deploysEnabled) {
    throw new Error("Redeploy and rollback are off for this site. Turn them on in Settings first.");
  }
  if (action === "restart_container" && site.runtime !== "docker") throw new Error("This site does not run in Docker.");
  if (action === "restart_pm2_process" && site.runtime !== "pm2") throw new Error("This site does not run under PM2.");
  if (!site.allowedTargets.includes(target)) throw new Error(`${target} is not on the allowed list for this site. Change it in Settings.`);
  const duplicate = db().commands.some(
    (c) => c.siteId === siteId && c.action === action && c.target === target && c.status === "pending_approval",
  );
  if (duplicate) throw new Error("The same request is already waiting for approval.");

  const now = Date.now();
  const command: Command = {
    id: newId("cmd"),
    siteId,
    siteName: site.name,
    incidentId: null,
    action,
    target,
    status: "pending_approval",
    reason: "Requested by the owner from the dashboard.",
    requestedAt: iso(now),
    expiresAt: iso(now + db().settings.approvalTimeoutMinutes * MINUTE),
    decidedAt: null,
    decidedBy: null,
    decidedVia: null,
  };
  db().commands.push(command);
  log("Owner (dashboard)", "Requested an action", `${action} ${target} on ${site.name}. Waiting for approval.`);
  return command;
}

export async function setActionsEnabled(siteId: string, enabled: boolean): Promise<Site> {
  await sleep(300);
  const site = find(siteId);
  if (site.ownership !== "active") throw new Error("Verify the domain before turning on actions.");
  site.actionsEnabled = enabled;
  log("Owner", enabled ? "Actions turned on" : "Actions turned off", `${site.name}: restart, redeploy and rollback ${enabled ? "may" : "may not"} be requested.`);
  return toSite(site);
}

export async function setDeploysEnabled(siteId: string, enabled: boolean): Promise<Site> {
  await sleep(300);
  const site = find(siteId);
  if (site.ownership !== "active") throw new Error("Verify the domain before turning on redeploy and rollback.");
  site.deploysEnabled = enabled;
  log("Owner", enabled ? "Deploys turned on" : "Deploys turned off", `${site.name}: redeploy and rollback ${enabled ? "may" : "may not"} be requested.`);
  return toSite(site);
}

export async function setCodeAccess(siteId: string, enabled: boolean): Promise<Site> {
  await sleep(300);
  const site = find(siteId);
  if (site.ownership !== "active") throw new Error("Verify the domain before letting the assistant read the code.");
  site.codeAccess = enabled;
  log("Owner", enabled ? "Code reading turned on" : "Code reading turned off", `${site.name}: the assistant ${enabled ? "may" : "may not"} read the code (read only).`);
  return toSite(site);
}

export async function setCollectorPaused(siteId: string, paused: boolean): Promise<Site> {
  await sleep(300);
  const site = find(siteId);
  if (site.ownership !== "active") throw new Error("Verify the domain first.");
  site.collectorPaused = paused;
  log("Owner", paused ? "Collector paused" : "Collector resumed", `${site.name}: ${paused ? "nothing the collector sends is stored" : "samples are stored again"}.`);
  return toSite(site);
}

/** Frees database space. The login always stays; "data" keeps the sites and settings, "everything" deletes the sites too. */
export async function clearData(level: ClearLevel, confirm: string): Promise<ClearResult> {
  await sleep(700);
  const word = level === "everything" ? "DELETE EVERYTHING" : "CLEAR";
  if (confirm.trim().toUpperCase() !== word) throw new Error(`Type ${word} to confirm.`);
  const s = db();
  const deleted: Record<string, number> = { incidents: s.incidents.length, commands: s.commands.length, audit_log: s.audit.length };
  s.incidents = [];
  s.commands = [];
  s.audit = [];
  if (level === "everything") {
    deleted.sites = s.sites.length;
    s.sites = [];
  }
  return { level, deleted, total: Object.values(deleted).reduce((a, b) => a + b, 0), failed: [] };
}

export async function setAllowedTargets(siteId: string, targets: string[]): Promise<Site> {
  await sleep(250);
  const site = find(siteId);
  const known = new Set(site.services.map((s) => s.name));
  const unknown = targets.filter((t) => !known.has(t));
  if (unknown.length > 0) throw new Error(`Unknown container or process: ${unknown.join(", ")}`);
  site.allowedTargets = targets;
  log("Owner", "Allowed list changed", `${site.name}: actions may target ${targets.length === 0 ? "nothing" : targets.join(", ")}.`);
  return toSite(site);
}

export async function addSite(rawHostname: string, runtime: Runtime = "docker", proxy: Proxy = "none"): Promise<SiteDetail> {
  await sleep(500);
  const hostname = normalizeHostname(rawHostname);
  const sites = db().sites;
  if (sites.length >= MAX_SITES) throw new Error(`You can add up to ${MAX_SITES} sites for now.`);
  if (sites.some((s) => s.hostname === hostname)) throw new Error("This domain is already in your account.");

  const id = newId("site");
  const record: SiteRecord = {
    id,
    name: hostname,
    hostname,
    url: `https://${hostname}`,
    ownership: "pending",
    detected: null,
    status: "unverified",
    lastSeenAt: null,
    runtime,
    proxy,
    actionsEnabled: false,
    deploysEnabled: false,
    codeAccess: false,
    collectorPaused: false,
    latest: null,
    openIncidents: 0,
    collector: { online: false, lastReportAt: null },
    uptime24h: null,
    sslExpiresAt: null,
    domainExpiresAt: null,
    incident: null,
    allowedTargets: [],
    services: [],
    errorLogs: [],
    verification: { recordName: `_watchdog.${hostname}`, recordValue: `watchdog-verify=${randomToken().slice(3, 35)}` },
    profile: null,
    verifyAttempts: 0,
  };
  sites.push(record);
  log("Owner", "Site added", `${hostname} (${runtime === "docker" ? "Docker" : "PM2"}) is waiting for its DNS TXT record.`);
  return toDetail(record);
}

/**
 * The first check of a site always says the record is not found yet (DNS takes time to spread),
 * so the "not yet" message can be seen. The next check succeeds and returns the token once.
 */
/** The demo has no suspended sites; this only keeps the two backends the same shape. */
export async function startReverify(siteId: string): Promise<void> {
  await sleep(300);
  find(siteId);
}

export async function verifySite(siteId: string): Promise<CollectorToken> {
  await sleep(900);
  const site = find(siteId);
  if (site.ownership === "active") throw new Error("This domain is already verified.");
  site.verifyAttempts += 1;
  if (site.verifyAttempts < 2) {
    throw new Error(`No TXT record found at ${site.verification?.recordName}. DNS can take a few minutes; try again shortly.`);
  }
  site.ownership = "active";
  // No collector has reported yet, so we cannot say up or down.
  site.status = "unknown";
  site.verification = null;
  log("Owner", "Domain verified", `${site.hostname} ownership was confirmed with a DNS TXT record.`);
  return { token: randomToken() };
}

export async function rotateToken(siteId: string): Promise<CollectorToken> {
  await sleep(500);
  const site = find(siteId);
  if (site.ownership !== "active") throw new Error("Verify the domain first.");
  log("Owner", "Collector token rotated", `${site.name}: the old token stopped working.`);
  return { token: randomToken() };
}

/** Check a site right now instead of waiting for the next collector report. */
export async function scanSite(siteId: string): Promise<ScanResult> {
  await sleep(1200);
  const site = find(siteId);
  if (site.ownership !== "active") throw new Error("Verify the domain before scanning it.");

  const latest = site.latest;
  // A quiet collector cannot be scanned from here, so the answer stays "unknown", never "down".
  if (site.collector.online) {
    site.lastSeenAt = iso(Date.now());
    site.collector = { online: true, lastReportAt: iso(Date.now()) };
    if (latest && site.status !== "down") {
      const wobble = (value: number, spread: number) => Math.min(100, Math.max(0, Math.round(value + (Math.random() - 0.5) * spread)));
      const slow = site.status === "degraded";
      site.latest = {
        ...latest,
        cpu: wobble(latest.cpu, 10),
        ram: wobble(latest.ram, 4),
        responseMs: slow ? Math.round(2000 + Math.random() * 600) : Math.round(120 + Math.random() * 140),
        httpStatus: 200,
      };
    }
  }
  const status = site.status === "unverified" ? "unknown" : site.status;
  return { siteId, siteName: site.name, status, responseMs: status === "unknown" ? null : site.latest?.responseMs ?? null };
}

export async function scanAll(): Promise<ScanResult[]> {
  const targets = db().sites.filter((s) => s.ownership === "active");
  return Promise.all(targets.map((s) => scanSite(s.id)));
}

export async function removeSite(siteId: string): Promise<void> {
  await sleep(400);
  const site = find(siteId);
  db().sites = db().sites.filter((s) => s.id !== siteId);
  log("Owner", "Site removed", `${site.hostname} and its data were deleted.`);
}

export async function saveSettings(next: AlertSettings): Promise<AlertSettings> {
  await sleep(350);
  const inRange = (value: number, min: number, max: number) => Number.isFinite(value) && value >= min && value <= max;
  if (!inRange(next.approvalTimeoutMinutes, 1, 120)) throw new Error("Approval timeout must be between 1 and 120 minutes.");
  for (const [label, value] of [["CPU", next.cpuPercent], ["Memory", next.ramPercent], ["Disk", next.diskPercent]] as const) {
    if (!inRange(value, 1, 100)) throw new Error(`${label} limit must be between 1 and 100 percent.`);
  }
  if (!inRange(next.slowResponseMs, 100, 60_000)) throw new Error("Slow response limit must be between 100 and 60000 ms.");
  const time = /^([01]\d|2[0-3]):[0-5]\d$/;
  if (next.quietHours.enabled && (!time.test(next.quietHours.from) || !time.test(next.quietHours.to))) {
    throw new Error("Quiet hours need a start and end time.");
  }
  if (next.quietHours.enabled && next.quietHours.from === next.quietHours.to) {
    throw new Error("Quiet hours start and end cannot be the same time.");
  }
  db().settings = structuredClone(next);
  log("Owner", "Alert settings changed", "Limits, approval timeout or quiet hours were updated.");
  return structuredClone(db().settings);
}

export async function addPerson(input: { name: string; phone: string }): Promise<Person> {
  await sleep(350);
  const name = input.name.trim().replace(/\s+/g, " ");
  const phone = input.phone.replace(/[\s().-]/g, "");
  if (!name || name.length > 80) throw new Error("Enter a name of up to 80 characters.");
  if (!PHONE_RE.test(phone)) throw new Error("Enter the WhatsApp number with the country code, for example +923001234567.");
  if (db().people.some((p) => p.phone === phone)) throw new Error("This number is already added.");
  const person: Person = { id: newId("p"), name, phone, role: "viewer", verified: true };
  db().people.push(person);
  log("Owner", "Person added", `${name} gets alerts on WhatsApp.`);
  return person;
}

export async function removePerson(personId: string): Promise<void> {
  await sleep(300);
  const person = db().people.find((p) => p.id === personId);
  if (!person) throw new Error("Person not found");
  if (person.role === "owner" && db().people.filter((p) => p.role === "owner").length === 1) {
    throw new Error("There must be at least one owner.");
  }
  db().people = db().people.filter((p) => p.id !== personId);
  log("Owner", "Person removed", `${person.name} no longer gets alerts.`);
}

export async function updatePerson(personId: string, changes: { name?: string; phone?: string }): Promise<Person> {
  await sleep(300);
  const person = db().people.find((p) => p.id === personId);
  if (!person) throw new Error("Person not found");
  if (changes.name !== undefined) {
    const name = changes.name.trim().replace(/\s+/g, " ");
    if (!name || name.length > 80) throw new Error("Enter a name of up to 80 characters.");
    person.name = name;
  }
  if (changes.phone !== undefined) {
    const phone = changes.phone.replace(/[\s().-]/g, "");
    if (!PHONE_RE.test(phone)) throw new Error("Enter the WhatsApp number with the country code, for example +923001234567.");
    if (db().people.some((p) => p.id !== personId && p.phone === phone)) throw new Error("This number is already added.");
    person.phone = phone;
    person.verified = true;
  }
  log("Owner", "Number changed", `${person.isSelf ? "Your WhatsApp number" : person.name} was updated.`);
  return person;
}

/** The demo has no server to stream from: the steps of the canned answer are played one by one, then the answer. */
export async function askAgentStreaming(question: string, siteId: string | undefined, onStep?: (step: TraceStep) => void, history?: ChatTurn[]): Promise<ChatAnswer> {
  void history; // the demo answers from fixed text, so earlier turns change nothing
  const answer = await askAgent(question, siteId);
  for (const step of answer.trace) {
    onStep?.(step);
    await sleep(250);
  }
  return answer;
}

export async function askAgent(question: string, siteId?: string): Promise<ChatAnswer> {
  await sleep(900);
  const text = question.toLowerCase();
  const now = Date.now();
  const step = (i: number, kind: TraceStep["kind"], title: string, detail: string): TraceStep => ({ id: `q${i}`, at: iso(now + i * 400), kind, title, detail });
  const site = siteId ? db().sites.find((s) => s.id === siteId) ?? null : null;

  if (/(attack|ddos|flood|brute|traffic)/.test(text)) {
    const incident = db().incidents.find((i) => i.type === "suspected_attack" && i.status === "open" && (!site || i.siteId === site.id));
    if (!incident) {
      return { answer: "I see no unusual traffic right now.", trace: [step(1, "tool", "Read request rate", "Requests per second look normal for every site.")] };
    }
    return {
      answer: `${incident.siteName}: ${incident.summary} Confidence: ${incident.diagnosis?.confidence ?? "unknown"}. ${incident.advice?.[0] ?? ""} I cannot block anything myself.`,
      trace: [
        step(1, "tool", "Read request rate", "Requests per second are about 12 times normal."),
        step(2, "tool", "Read the access log summary", "Three addresses sent most requests, almost all to /login."),
        step(3, "decision", "Advice only", "No action is proposed. Blocking is left to the owner."),
      ],
    };
  }
  if (/(down|not working|not answer|offline|crash|why)/.test(text) && !/(slow)/.test(text)) {
    if (site) {
      const incident = summaryFor(site.id);
      if (site.status === "unknown") {
        return {
          answer: `${site.name} is not down as far as I know. Its collector stopped reporting ${Math.round((now - Date.parse(site.collector.lastReportAt ?? iso(now))) / 60_000)} minutes ago, so I cannot see the site at all. Check that the collector is running on the server.`,
          trace: [step(1, "tool", "Read collector status", "No report from the collector since the last check.")],
        };
      }
      if (!incident) {
        return { answer: `${site.name} looks fine. I see no open problem.`, trace: [step(1, "tool", "Read site status", `${site.name} is ${site.status}, no open incident.`)] };
      }
      if (incident.diagnosis?.confidence === "unsure") {
        return {
          answer: `I am not sure why ${site.name} is slow. I checked CPU, the containers, the proxy log and last week's load. Several causes fit (a busy neighbour on the host, the search service, disk waits), so I did not propose an action. Open the diagnosis to see what I looked at.`,
          trace: [
            step(1, "tool", "Read CPU details", "Steal 6.5%, I/O wait 9.8%."),
            step(2, "tool", "Read the proxy log", "Slow requests mostly go to /search."),
            step(3, "decision", "Not sure", "No single cause stands out, so no action is proposed."),
          ],
        };
      }
      return {
        answer: `${site.name} is down. Likely cause: ${incident.diagnosis?.likelyCause} (confidence: ${incident.diagnosis?.confidence}, based on ${incident.diagnosis?.evidenceCount} tool results). I asked for approval to restart only that process; you can approve it on the dashboard.`,
        trace: [
          step(1, "tool", "Read site status", `${site.name} has not answered for several checks.`),
          step(2, "tool", "Read process list", "The process is stopped; the last exit was an out of memory error."),
          step(3, "tool", "Read the proxy log", "Connection refused to the upstream."),
          step(4, "decision", "Proposed a restart", "A single-process restart is the smallest safe action."),
        ],
      };
    }
    const down = db().sites.filter((s) => s.status === "down");
    const unknown = db().sites.filter((s) => s.status === "unknown");
    const parts: string[] = [];
    if (down.length > 0) parts.push(`${down.map((s) => s.name).join(", ")} ${down.length === 1 ? "is" : "are"} down`);
    if (unknown.length > 0) parts.push(`${unknown.map((s) => s.name).join(", ")} stopped reporting, so I cannot tell if ${unknown.length === 1 ? "it is" : "they are"} up`);
    return {
      answer: parts.length > 0 ? `${parts.join(". ")}.` : "All your verified sites are answering right now.",
      trace: [step(1, "tool", "Read site status", "Checked the latest status and collector of every verified site.")],
    };
  }
  if (/(error|log)/.test(text)) {
    const sites = site ? [site] : db().sites.filter((s) => s.ownership === "active");
    const recent = sites.flatMap((s) => s.errorLogs.filter((l) => now - Date.parse(l.at) <= HOUR).map((l) => `${s.name}: ${l.message}`));
    return {
      answer: recent.length === 0 ? "No errors in the last hour." : `${recent.length} error${recent.length === 1 ? "" : "s"} or warning${recent.length === 1 ? "" : "s"} in the last hour. Newest: ${recent[0]}`,
      trace: [step(1, "tool", "Read error log", "Looked at the last hour. Passwords and tokens are hidden before I read them.")],
    };
  }
  if (/(slow|speed|response|latency)/.test(text)) {
    const target = site ?? db().sites.find((s) => s.status === "degraded") ?? db().sites[0];
    const ms = target.latest?.responseMs;
    return {
      answer: ms == null ? `${target.name} is not answering, so there is no response time.` : `${target.name} answers in about ${ms} ms. ${target.status === "degraded" ? "That is slow for this site." : "That is normal."}`,
      trace: [step(1, "tool", "Read response times", `Last hour for ${target.name}.`)],
    };
  }
  if (/(cpu|memory|ram|disk|load)/.test(text)) {
    const list = site ? [site] : db().sites.filter((s) => s.latest);
    return {
      answer: list.map((s) => `${s.name}: CPU ${s.latest?.cpu}%, memory ${s.latest?.ram}%, disk ${s.latest?.disk}%`).join(". ") + ".",
      trace: [step(1, "tool", "Read latest metrics", "Took the newest sample.")],
    };
  }
  return {
    answer: "I can check if a site is down, why it is slow, recent errors, and its CPU, memory and disk. I can only ask for restart, redeploy or rollback, and only you can approve it.",
    trace: [step(1, "decision", "No tool needed", "The question was general, so no data was read.")],
  };
}

// ---- WhatsApp (the demo has no WhatsApp: this is a fixed picture of how the live page looks)

export async function getWhatsappStatus(): Promise<WhatsappStatus> {
  await sleep();
  const now = Date.now();
  return {
    canSend: false,
    canReceive: false,
    businessNumber: null,
    chatLink: null,
    lastProblem: null,
    people: db().people.map((p) => ({ name: p.name, phone: p.phone, kind: p.role === "owner" ? "owner" : "contact", verified: p.verified, isSelf: p.isSelf === true, windowOpen: false, windowClosesAt: null })),
    messages: [{ id: "m1", direction: "in", phone: "+923001234567", text: "status", type: "text", status: null, at: iso(now - 60_000) }],
  };
}

export async function sendWhatsappTest(): Promise<void> {
  await sleep();
  throw new Error("The demo has no WhatsApp. Switch to live mode to send a test message.");
}

// ---- saved history, incident story and server updates (the demo keeps none of them: the live dashboard shows the real ones)

export async function getChatHistory(limit = 30, before?: string): Promise<HistoryPage> {
  void limit;
  void before;
  await sleep();
  return { items: [], nextBefore: null };
}

/** The demo has no saved runs per incident: the agent's runs page shows the demo runs. */
export async function getIncidentRuns(incidentId: string): Promise<AgentRunRecord[]> {
  void incidentId;
  await sleep();
  return [];
}

/** A canned diagnosis, saved on the demo incident so the page shows it like the real one. */
export async function diagnoseIncident(incidentId: string): Promise<{ diagnosis: Diagnosis | null; runId: string | null; outcome: string; reply: string }> {
  await sleep(900);
  const incident = db().incidents.find((i) => i.id === incidentId);
  if (!incident) throw new Error("Incident not found");
  const diagnosis: Diagnosis = {
    likelyCause: "runaway_process", confidence: "medium", evidenceCount: 3, toolCalls: 3,
    explanation: "One worker process used most of the CPU for the whole window while traffic stayed normal.",
    otherCauses: ["traffic_spike"], reply: "The demo agent looked at processes, containers and metrics: one worker used most of the CPU.",
    runId: null, diagnosedAt: new Date().toISOString(),
  };
  incident.diagnosis = diagnosis;
  return { diagnosis, runId: null, outcome: "answered", reply: diagnosis.reply ?? "" };
}

export async function getIncidentRecovery(incidentId: string): Promise<IncidentRecovery | null> {
  await sleep();
  const incident = db().incidents.find((i) => i.id === incidentId);
  if (!incident?.resolvedAt) return null;
  return { how: "recovered", summary: "It cleared by itself: the readings went back under the limit. WatchDog ran nothing.", readings: [] };
}

export async function getIncidentTimeline(incidentId: string): Promise<TimelineEvent[]> {
  void incidentId;
  await sleep();
  return [];
}

export async function getServerUpdates(siteId: string): Promise<ServerUpdates | null> {
  void siteId;
  await sleep();
  return { upgradable: 14, security: 3, restartNeeded: true, packages: ["openssl", "libc6", "nginx"], os: "Ubuntu 22.04 LTS", reportedAt: iso(Date.now() - 2 * HOUR) };
}

export async function checkWhatsapp(): Promise<WhatsappCheck> {
  await sleep();
  return { ok: false, problem: "The demo has no WhatsApp. Switch to live mode to test the real connection." };
}

export async function getSiteLibraries(siteId: string): Promise<SiteLibraries | null> {
  void siteId;
  await sleep();
  return {
    projects: ["frontend", "api"], count: 412, truncated: false, checkedAt: iso(Date.now() - 3 * HOUR), reportedAt: iso(Date.now() - 3 * HOUR),
    problems: [
      { id: "GHSA-demo-0001", package: "lodash", version: "4.17.15", severity: "HIGH", fixedIn: "4.17.21", summary: "Prototype pollution in lodash" },
      { id: "GHSA-demo-0002", package: "express", version: "4.17.1", severity: "MEDIUM", fixedIn: "4.19.2", summary: "Open redirect in malformed URLs" },
    ],
  };
}

export async function getDeployProfile(siteId: string): Promise<DeployProfile | null> {
  void siteId;
  await sleep();
  return {
    projects: [{ name: "shop", folder: "shop", services: ["web", "db"], git: { branch: "main", commit: "abc1234d", dirty: false } }],
    runbooks: [
      { target: "app-shop", kind: "app", actions: ["redeploy", "rollback"], project: "shop", commands: { redeploy: ["stop if the folder has uncommitted changes", "git pull --ff-only", "docker compose up -d --build"], rollback: ["git checkout --detach <the commit remembered before the last redeploy>", "docker compose up -d --build"] } },
      { target: "shop-web-1", kind: "service", actions: ["redeploy"], project: "shop", commands: { redeploy: ["docker compose up -d --build web"] } },
    ],
    learnedAt: iso(Date.now() - 2 * HOUR),
  };
}

// ---- live activity (demo): a story that moves on its own, so the Live Ops panel shows work in progress

const DEMO_TOOLS = ["get_status", "docker_containers", "docker_logs", "get_metrics", "read_code", "http_check", "get_error_logs"];
const DEMO_PROBES = ["docker_stats", "system_info", "docker_logs", "listening_ports", "disk_usage"];

export async function getLiveActivity(): Promise<LiveActivity> {
  await sleep(120);
  const now = Date.now();
  const tick = Math.floor(now / 4000); // the story moves on every 4 seconds
  const sites = db().sites.filter((s) => s.ownership === "active");
  const siteName = (i: number) => sites[i % Math.max(1, sites.length)]?.name ?? "Acme Shop";
  const events: LiveEvent[] = [];

  // The agent answers a question: its tool steps appear one after the other, then it is done.
  const phase = tick % 8;
  const runId = `run-${Math.floor(tick / 8)}`;
  events.push({
    id: runId, at: iso(now - phase * 4000), kind: "agent", state: phase < 6 ? "running" : "done", runId,
    title: phase < 6 ? "Agent is investigating" : "Agent answered", detail: "why is the shop slow?", site: siteName(0), durationMs: phase < 6 ? null : 21_400,
  });
  for (let step = 0; step < Math.min(phase, 5); step++) {
    events.push({
      id: `${runId}-s${step}`, at: iso(now - (phase - step) * 4000 + 1500), kind: "tool", state: step === phase - 1 && phase < 6 ? "running" : "done", runId,
      title: DEMO_TOOLS[step], detail: ["site is up, 2 open incidents", "9 containers, 1 restarting", "42 lines, 3 errors", "CPU 71% avg, rising", "src/api/orders.ts line 88"][step],
      site: siteName(0), durationMs: 300 + step * 420,
    });
  }

  // The collector answers live reads.
  for (let i = 0; i < 3; i++) {
    const state = (tick + i) % 3 === 0 ? "running" : (tick + i) % 7 === 0 ? "failed" : "done";
    events.push({
      id: `probe-${tick - i}`, at: iso(now - i * 9000 - 2000), kind: "probe", state,
      title: DEMO_PROBES[(tick + i) % DEMO_PROBES.length], detail: state === "failed" ? "the collector did not answer in time" : state === "running" ? "asking the server" : "answered",
      site: siteName(i),
    });
  }

  // An approved action runs, then finishes.
  events.push({
    id: `cmd-${Math.floor(tick / 5)}`, at: iso(now - (tick % 5) * 4000), kind: "command", state: tick % 5 < 3 ? "running" : "done",
    title: "Restart the container acme-worker", detail: tick % 5 < 3 ? "running on the server" : "running again after 6 s, the site answers", site: siteName(0),
  });

  for (const site of sites) {
    events.push({ id: `beat-${site.id}-${tick}`, at: iso(now - (tick % 3) * 1000), kind: "collector", state: "done", title: "Collector reported", detail: "metrics, services and logs", site: site.name });
  }

  const beats: CollectorBeat[] = sites.map((s, i) => ({
    siteId: s.id, site: s.name, at: iso(now - ((tick + i) % 4) * 7000),
    cpu: Math.round(30 + 25 * Math.abs(Math.sin(tick / 3 + i))), ram: Math.round(50 + 15 * Math.abs(Math.cos(tick / 4 + i))),
    responseMs: Math.round(140 + 90 * Math.abs(Math.sin(tick / 2 + i))), up: s.status !== "down",
  }));
  events.sort((a, b) => Date.parse(b.at) - Date.parse(a.at));
  return { events, beats };
}

// ---- agent runs (demo): a few finished ones, and one that is working right now

function demoStep(index: number, type: string, at: number, summary: string, tool: string | null = null, args: Record<string, unknown> | null = null, durationMs = 400): AgentRunStep {
  const role = roleOf(type);
  return { index, type, agent: role.agent, by: role.by, tool, args, summary, durationMs, at: iso(at) };
}

function demoAction(
  id: string, action: string, target: string, detail: string | null, status: RunAction["status"], requestedAt: number, decidedAt: number | null,
  decidedVia: RunAction["decidedVia"] = null, startedAt: number | null = null, finishedAt: number | null = null, output: string | null = null,
): RunAction {
  return {
    id, code: id.replace(/-/g, "").slice(0, 6), action, target, detail, status, reason: "the owner asked", requestedAt: iso(requestedAt),
    decidedAt: decidedAt === null ? null : iso(decidedAt), decidedVia, startedAt: startedAt === null ? null : iso(startedAt),
    finishedAt: finishedAt === null ? null : iso(finishedAt), output, error: null,
  };
}

export async function listAgentRuns(): Promise<AgentRunRecord[]> {
  await sleep(150);
  const now = Date.now();
  const phase = Math.floor(now / 4000) % 8; // the live run moves on every 4 seconds, like getLiveActivity
  const started = now - phase * 4000;
  const liveSteps: AgentRunStep[] = [
    demoStep(1, "intent", started + 900, "diagnose: asks why the shop is slow", null, null, 820),
    demoStep(2, "tool", started + 4000, "site is up, reply 1.8 s, 2 open incidents", "get_status", {}, 310),
    demoStep(3, "tool", started + 8000, "9 containers, acme-worker restarting", "docker_containers", { all: true }, 640),
    demoStep(4, "tool", started + 12000, "42 lines, 3 TimeoutError in orders", "docker_logs", { name: "acme-api", errors_only: true, minutes: 30 }, 980),
    demoStep(5, "tool", started + 16000, "src/api/orders.ts line 88: a query without an index", "read_code", { action: "read", path: "src/api/orders.ts", start: 70 }, 1200),
    demoStep(6, "rank", started + 20000, "slow_database 0.82, runaway_process 0.21", null, null, 2100),
    demoStep(7, "gate", started + 21000, "answered: high confidence, evidence E3 and E4", null, null, 2),
    demoStep(8, "reply", started + 24000, "The shop is slow because the orders query waits on the database...", null, null, 3100),
  ];
  const live: AgentRunRecord = {
    id: `run-live-${Math.floor(now / 32000)}`, site: "Acme Shop", channel: "whatsapp", input: "shop itni slow kyun hai?",
    reply: phase >= 7 ? "Maine logs aur code check kiye: orders ka query database par ruk raha hai (src/api/orders.ts line 88) [E3, E4]. Index lagane se ye theek ho sakta hai." : null,
    status: phase >= 7 ? "completed" : "running", outcome: phase >= 7 ? "answered" : null, error: null,
    promptTokens: 1800 + phase * 2100, completionTokens: 120 + phase * 90, costUsd: 0.0009 * (phase + 1), provider: "openai", model: "gpt-4o-mini",
    startedAt: iso(started), finishedAt: phase >= 7 ? iso(started + 25000) : null,
    steps: liveSteps.slice(0, Math.max(1, phase + 1)),
    actions: [],
  };
  const done = (id: string, minutesAgo: number, channel: AgentRunRecord["channel"], input: string, reply: string, outcome: string, steps: AgentRunStep[], actions: RunAction[] = []): AgentRunRecord => ({
    actions,
    id, site: "Acme Shop", channel, input, reply, status: "completed", outcome, error: null, promptTokens: 9400, completionTokens: 610, costUsd: 0.0041,
    provider: channel === "whatsapp" ? "anthropic" : "openai", model: channel === "whatsapp" ? "claude-haiku-5-5" : "gpt-4o-mini",
    startedAt: iso(now - minutesAgo * MINUTE), finishedAt: iso(now - minutesAgo * MINUTE + 14000), steps,
  });
  const t = (m: number, s: number) => now - m * MINUTE + s * 1000;
  return [
    live,
    done("run-d1", 6, "web", "restart the worker container", "I asked for your approval: restart acme-worker. Should I run it?", "action_proposed", [
      demoStep(1, "intent", t(6, 1), "action: restart_container acme-worker", null, null, 700),
      demoStep(2, "tool", t(6, 2), "acme-worker is restarting, 4 restarts so far", "get_container_status", {}, 120),
      demoStep(3, "policy", t(6, 3), "allowed: asked the owner to approve restart_container on acme-worker", null, null, 15),
      demoStep(4, "reply", t(6, 6), "I asked for your approval: restart acme-worker...", null, null, 2400),
    ], [demoAction("c1a2b3c4-0000-4000-8000-000000000001", "restart_container", "acme-worker", null, "pending_approval", t(6, 4), null)]),
    done("run-d2", 22, "whatsapp", "nginx reload kro", "Request 3fa9c1 bheji hai: `systemctl reload nginx`. Approve karein to chalegi.", "answered", [
      demoStep(1, "intent", t(22, 1), "action: not a named action, the agent prepares it", null, null, 640),
      demoStep(2, "tool", t(22, 3), "nginx -t: syntax is ok", "webserver_config", { server: "nginx" }, 900),
      demoStep(3, "tool", t(22, 5), "asked the owner to approve request 3fa9c1", "request_command", { command: "systemctl reload nginx", reason: "the owner asked" }, 60),
      demoStep(4, "critic", t(22, 7), "ok: the draft matches the facts", null, null, 1100),
      demoStep(5, "reply", t(22, 9), "Request 3fa9c1 bheji hai...", null, null, 1900),
    ], [
      demoAction("3fa9c1d2-0000-4000-8000-000000000002", "run_command", "cmd-7d1e0c9a2b", "$ systemctl reload nginx", "succeeded", t(22, 5), t(20, 0), "whatsapp", t(20, 3), t(20, 4), "exit code 0"),
    ]),
    done("run-d4", 20, "whatsapp", "approve 3fa9c1", "Approved: Run a command on the server on Acme Shop. The collector runs it next.", "answered", [
      { index: 1, type: "approval", agent: "Owner approval", by: "owner", tool: "owner_command:approve", args: { code: "3fa9c1", action: "run_command" }, summary: "The owner approved request 3fa9c1: Run a command on the server on Acme Shop. The collector runs it next.", durationMs: 4, at: iso(t(20, 0)) },
    ]),
    done("run-d3", 75, "web", "how is my site?", "Acme Shop is up: CPU 34%, memory 58%, reply 210 ms [E1].", "answered", [
      demoStep(1, "intent", t(75, 1), "status: asks how the site is", null, null, 500),
      demoStep(2, "tool", t(75, 2), "up, CPU 34%, RAM 58%, reply 210 ms", "get_status", {}, 140),
      demoStep(3, "reply", t(75, 4), "Acme Shop is up...", null, null, 1500),
    ]),
  ];
}

/** A month of made-up runs: mostly OpenAI, with some Claude runs from a week when the owner tried it. Fixed numbers (no Math.random). */
export async function getAiUsage(days = 30): Promise<AiUsage> {
  await sleep(200);
  const now = Date.now();
  const rows: AiUsage["rows"] = [];
  const channels: AiUsage["rows"][number]["channel"][] = ["web", "whatsapp", "whatsapp", "incident"];
  for (let i = 0; i < 160; i++) {
    const hoursAgo = (i * 37) % (30 * 24) + (i % 5) * 0.3;
    const claude = hoursAgo > 7 * 24 && hoursAgo < 14 * 24;
    const prompt = 3200 + ((i * 977) % 9000);
    const completion = 180 + ((i * 131) % 700);
    rows.push({
      at: iso(now - hoursAgo * 3_600_000),
      provider: claude ? "anthropic" : "openai",
      model: claude ? (i % 3 === 0 ? "claude-sonnet-5-5" : "claude-haiku-5-5") : i % 7 === 0 ? "gpt-4o" : "gpt-4o-mini",
      channel: channels[i % channels.length],
      failed: i % 23 === 0,
      promptTokens: prompt,
      completionTokens: completion,
      costUsd: claude ? 0 : Math.round(((prompt * 0.15 + completion * 0.6) / 1_000_000) * 1e6) / 1e6,
    });
  }
  return { days, rows: rows.filter((r) => Date.parse(r.at) >= now - days * 86_400_000), current: { ...demoAi } };
}
