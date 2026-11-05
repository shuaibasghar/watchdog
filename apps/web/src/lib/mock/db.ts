/**
 * Dummy backend for the dashboard: an in-memory store that behaves like the future API.
 *
 * Nothing here is saved. A page reload brings back the starting data. When the real endpoints
 * exist, only `features/dashboard/hooks.ts` changes (it calls these functions today); the screens
 * and the types stay as they are.
 */
import type {
  AuditEntry,
  ChatAnswer,
  CollectorToken,
  Command,
  Incident,
  MetricPoint,
  MetricRange,
  ScanResult,
  Site,
  SiteDetail,
  TraceStep,
} from "@/types/dashboard";
import { buildMetrics, type MetricProfile } from "./seed";

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;
const MAX_SITES = 5;
const COMMAND_LIFETIME_MS = 15 * MINUTE;
const sleep = (ms = 300) => new Promise((resolve) => setTimeout(resolve, ms));
const iso = (ms: number) => new Date(ms).toISOString();

type SiteRecord = SiteDetail & { profile: MetricProfile | null; verifyAttempts: number };

type State = {
  sites: SiteRecord[];
  incidents: Incident[];
  commands: Command[];
  audit: AuditEntry[];
  nextId: number;
};

let state: State | null = null;

function seedState(): State {
  const now = Date.now();

  const sites: SiteRecord[] = [
    {
      id: "site-shop",
      name: "Acme Shop",
      hostname: "shop.acme-traders.pk",
      url: "https://shop.acme-traders.pk",
      ownership: "active",
      status: "up",
      lastSeenAt: iso(now - 20_000),
      runtime: "docker",
      proxy: "caddy",
      actionsEnabled: true,
      latest: { cpu: 34, cpuSteal: 0.4, cpuIowait: 1.2, ram: 61, disk: 58, responseMs: 182, httpStatus: 200 },
      openIncidents: 0,
      services: [
        { name: "acme-web", kind: "container", state: "running", uptimeSeconds: 3 * 86400 + 4000, restarts: 0 },
        { name: "acme-worker", kind: "container", state: "running", uptimeSeconds: 2 * 86400, restarts: 1 },
        { name: "redis", kind: "container", state: "running", uptimeSeconds: 9 * 86400, restarts: 0 },
      ],
      errorLogs: [
        { at: iso(now - 12 * MINUTE), level: "error", source: "caddy", message: "dial tcp 172.18.0.4:3000: connect: connection refused" },
        { at: iso(now - 47 * MINUTE), level: "warning", source: "acme-web", message: "slow query: SELECT * FROM orders took 1840 ms" },
        { at: iso(now - 3 * HOUR), level: "warning", source: "acme-worker", message: "retrying job email:send (attempt 2 of 5)" },
      ],
      verification: null,
      profile: { seed: 11, cpu: 34, ram: 61, disk: 58, responseMs: 180 },
      verifyAttempts: 0,
    },
    {
      id: "site-api",
      name: "Acme API",
      hostname: "api.acme-traders.pk",
      url: "https://api.acme-traders.pk",
      ownership: "active",
      status: "down",
      lastSeenAt: iso(now - 15_000),
      runtime: "pm2",
      proxy: "nginx",
      actionsEnabled: true,
      latest: { cpu: 7, cpuSteal: 0.1, cpuIowait: 0.3, ram: 48, disk: 71, responseMs: null, httpStatus: null },
      openIncidents: 1,
      services: [{ name: "acme-api", kind: "pm2", state: "stopped", uptimeSeconds: 0, restarts: 14 }],
      errorLogs: [
        { at: iso(now - 18 * MINUTE), level: "error", source: "nginx", message: "connect() failed (111: Connection refused) while connecting to upstream 127.0.0.1:4000" },
        { at: iso(now - 19 * MINUTE), level: "error", source: "pm2", message: "acme-api: process exited with code 1 (out of memory)" },
      ],
      verification: null,
      profile: { seed: 22, cpu: 12, ram: 48, disk: 71, responseMs: 240, downForMinutes: 18 },
      verifyAttempts: 0,
    },
    {
      id: "site-blog",
      name: "Acme Blog",
      hostname: "blog.acme-traders.pk",
      url: "https://blog.acme-traders.pk",
      ownership: "pending",
      status: "pending",
      lastSeenAt: null,
      runtime: "docker",
      proxy: "none",
      actionsEnabled: false,
      latest: null,
      openIncidents: 0,
      services: [],
      errorLogs: [],
      verification: { recordName: "_watchdog.blog.acme-traders.pk", recordValue: "watchdog-verify=7f3c9a1e5b2d4086a9c1e3f5d7b92a40" },
      profile: null,
      verifyAttempts: 0,
    },
  ];

  const downSteps: TraceStep[] = [
    { id: "t1", at: iso(now - 18 * MINUTE), kind: "observation", title: "Site stopped answering", detail: "3 checks in a row returned no response from https://api.acme-traders.pk." },
    { id: "t2", at: iso(now - 17 * MINUTE), kind: "tool", title: "Checked the process list", detail: "pm2 shows acme-api as stopped, 14 restarts. The last exit was an out of memory error." },
    { id: "t3", at: iso(now - 17 * MINUTE), kind: "tool", title: "Read the proxy log", detail: "nginx reports connection refused to the upstream on port 4000." },
    { id: "t4", at: iso(now - 16 * MINUTE), kind: "decision", title: "Proposed a restart", detail: "Restarting only the acme-api process is the smallest safe fix. Memory was 48% overall, so the crash was inside this process." },
    { id: "t5", at: iso(now - 16 * MINUTE), kind: "approval", title: "Waiting for the owner", detail: "Approval was requested. Nothing runs until it is approved." },
  ];

  const incidents: Incident[] = [
    {
      id: "inc-1",
      siteId: "site-api",
      siteName: "Acme API",
      type: "site_down",
      severity: "critical",
      status: "open",
      openedAt: iso(now - 18 * MINUTE),
      resolvedAt: null,
      summary: "The API is not answering. The acme-api process crashed with an out of memory error.",
      steps: downSteps,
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
      type: "disk_full",
      severity: "warning",
      status: "resolved",
      openedAt: iso(now - 5 * DAY),
      resolvedAt: iso(now - 5 * DAY + 3 * HOUR),
      summary: "Disk passed 90% because old container logs were never rotated. The owner cleaned them up.",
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
      requestedAt: iso(now - 16 * MINUTE + 10 * MINUTE),
      expiresAt: iso(now + COMMAND_LIFETIME_MS - 6 * MINUTE),
      decidedAt: null,
      decidedBy: null,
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
      decidedBy: "Owner (WhatsApp)",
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
      decidedBy: "Owner (dashboard)",
    },
  ];

  const audit: AuditEntry[] = [
    { id: "aud-1", at: iso(now - 9 * DAY), actor: "Owner", event: "Site added", detail: "shop.acme-traders.pk ownership verified with a DNS TXT record." },
    { id: "aud-2", at: iso(now - 9 * DAY), actor: "Owner", event: "Actions turned on", detail: "Acme Shop: restart, redeploy and rollback may be requested." },
    { id: "aud-3", at: iso(now - 4 * DAY + 4 * MINUTE), actor: "Owner (dashboard)", event: "Rejected", detail: "rollback acme-web on Acme Shop." },
    { id: "aud-4", at: iso(now - 2 * DAY - 50 * MINUTE), actor: "Owner (WhatsApp)", event: "Approved", detail: "restart_container acme-worker on Acme Shop." },
    { id: "aud-5", at: iso(now - 2 * DAY - 45 * MINUTE), actor: "Collector", event: "Command succeeded", detail: "restart_container acme-worker finished in 4 seconds." },
  ];

  return { sites, incidents, commands, audit, nextId: 10 };
}

function db(): State {
  state ??= seedState();
  return state;
}

function openIncidentCount(siteId: string): number {
  return db().incidents.filter((i) => i.siteId === siteId && i.status === "open").length;
}

function toDetail(record: SiteRecord): SiteDetail {
  // Copy only the public fields; `profile` and `verifyAttempts` stay inside the dummy store.
  return {
    id: record.id,
    name: record.name,
    hostname: record.hostname,
    url: record.url,
    ownership: record.ownership,
    status: record.status,
    lastSeenAt: record.lastSeenAt,
    runtime: record.runtime,
    proxy: record.proxy,
    actionsEnabled: record.actionsEnabled,
    latest: record.latest,
    openIncidents: openIncidentCount(record.id),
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
    status: detail.status,
    lastSeenAt: detail.lastSeenAt,
    runtime: detail.runtime,
    proxy: detail.proxy,
    actionsEnabled: detail.actionsEnabled,
    latest: detail.latest,
    openIncidents: detail.openIncidents,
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
  return [...db().audit];
}

// ---- writes

export async function decideCommand(commandId: string, decision: "approve" | "reject"): Promise<Command> {
  await sleep(500);
  expireCommands();
  const command = db().commands.find((c) => c.id === commandId);
  if (!command) throw new Error("Command not found");
  if (command.status === "expired") throw new Error("This request expired. Ask again if it is still needed.");
  if (command.status !== "pending_approval") throw new Error("This request was already decided.");

  const site = find(command.siteId);
  if (decision === "approve" && !site.actionsEnabled) {
    throw new Error("Actions are turned off for this site. Turn them on in Settings first.");
  }

  command.decidedAt = iso(Date.now());
  command.decidedBy = "Owner (dashboard)";
  log(command.decidedBy, decision === "approve" ? "Approved" : "Rejected", `${command.action} ${command.target} on ${command.siteName}.`);

  if (decision === "reject") {
    command.status = "rejected";
    return command;
  }

  // The dummy collector "runs" the action at once and the site comes back.
  command.status = "succeeded";
  log("Collector", "Command succeeded", `${command.action} ${command.target} finished in 3 seconds.`);
  if (command.incidentId) {
    const incident = db().incidents.find((i) => i.id === command.incidentId);
    if (incident && incident.status === "open") {
      incident.status = "resolved";
      incident.resolvedAt = iso(Date.now());
      incident.steps.push({ id: newId("t"), at: iso(Date.now()), kind: "observation", title: "Back to normal", detail: "The site answers again. Incident closed." });
    }
    site.status = "up";
    site.latest = site.latest && { ...site.latest, responseMs: 210, httpStatus: 200 };
    site.services = site.services.map((s) => ({ ...s, state: "running", uptimeSeconds: 3 }));
    if (site.profile) site.profile = { ...site.profile, downForMinutes: undefined };
  }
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

export async function addSite(rawHostname: string): Promise<SiteDetail> {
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
    status: "pending",
    lastSeenAt: null,
    runtime: "docker",
    proxy: "none",
    actionsEnabled: false,
    latest: null,
    openIncidents: 0,
    services: [],
    errorLogs: [],
    verification: { recordName: `_watchdog.${hostname}`, recordValue: `watchdog-verify=${randomToken().slice(3, 35)}` },
    profile: null,
    verifyAttempts: 0,
  };
  sites.push(record);
  log("Owner", "Site added", `${hostname} is waiting for its DNS TXT record.`);
  return toDetail(record);
}

/**
 * The first check of a site always says the record is not found yet (DNS takes time to spread),
 * so the "not yet" message can be seen. The next check succeeds and returns the token once.
 */
export async function verifySite(siteId: string): Promise<CollectorToken> {
  await sleep(900);
  const site = find(siteId);
  if (site.ownership === "active") throw new Error("This domain is already verified.");
  site.verifyAttempts += 1;
  if (site.verifyAttempts < 2) {
    throw new Error(`No TXT record found at ${site.verification?.recordName}. DNS can take a few minutes; try again shortly.`);
  }
  site.ownership = "active";
  site.status = "down";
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

  site.lastSeenAt = iso(Date.now());
  const latest = site.latest;
  if (latest && site.status === "up") {
    const wobble = (value: number, spread: number) => Math.min(100, Math.max(0, Math.round(value + (Math.random() - 0.5) * spread)));
    site.latest = {
      ...latest,
      cpu: wobble(latest.cpu, 10),
      ram: wobble(latest.ram, 4),
      responseMs: Math.round(120 + Math.random() * 140),
      httpStatus: 200,
    };
  }
  return { siteId, siteName: site.name, status: site.status === "up" ? "up" : "down", responseMs: site.latest?.responseMs ?? null };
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

export async function askAgent(question: string): Promise<ChatAnswer> {
  await sleep(900);
  const text = question.toLowerCase();
  const now = Date.now();
  const step = (i: number, kind: TraceStep["kind"], title: string, detail: string): TraceStep => ({ id: `q${i}`, at: iso(now + i * 400), kind, title, detail });

  if (/(down|not working|not answer|offline|crash)/.test(text)) {
    const down = db().sites.filter((s) => s.status === "down");
    if (down.length === 0) {
      return { answer: "All your verified sites are answering right now.", trace: [step(1, "tool", "Read site status", "Checked the latest status of every verified site.")] };
    }
    const names = down.map((s) => s.name).join(", ");
    return {
      answer: `${names} ${down.length === 1 ? "is" : "are"} down. The process stopped after an out of memory error. I asked for approval to restart only that process; you can approve it under Approvals.`,
      trace: [
        step(1, "tool", "Read site status", `${down.length} site(s) are not answering: ${names}.`),
        step(2, "tool", "Read process list", "pm2 shows the process as stopped; the last exit was out of memory."),
        step(3, "decision", "Proposed restart_pm2_process", "A single-process restart is the smallest safe action."),
      ],
    };
  }
  if (/(slow|speed|response|latency)/.test(text)) {
    return {
      answer: "Acme Shop answers in about 180 ms on average, which is normal. There was one slow query 47 minutes ago (1.8 s on the orders table).",
      trace: [
        step(1, "tool", "Read response times", "Last hour: median 182 ms, highest 640 ms."),
        step(2, "tool", "Read error log", "Found one slow query warning from acme-web."),
      ],
    };
  }
  if (/(cpu|memory|ram|disk|load)/.test(text)) {
    return {
      answer: "Acme Shop: CPU 34%, memory 61%, disk 58%. Acme API: CPU 7%, memory 48%, disk 71%. Nothing is above the alert limits.",
      trace: [step(1, "tool", "Read latest metrics", "Took the newest sample for every verified site.")],
    };
  }
  return {
    answer: "I can check if a site is down, why it is slow, and its CPU, memory and disk. I can only ask for restart, redeploy or rollback, and only you can approve it.",
    trace: [step(1, "decision", "No tool needed", "The question was general, so no data was read.")],
  };
}
