/**
 * The real backend for the dashboard's reads: sites, status, metrics and incidents come straight
 * from Supabase. Row level security limits every query to the user's own tenants, so no tenant
 * filter is written here.
 *
 * Anything without a real backend yet is either empty (approvals, audit log) or refuses with a
 * clear message (actions, scans). Each of those is replaced when its backend step is built.
 */
import { ApiError, apiFetch, apiStream } from "@/lib/api-client";
import { RANGE_SETTINGS } from "@/lib/ranges";
import { getSupabase } from "@/lib/supabase/client";
import { roleOf } from "@/lib/agent-roles";
import { providerOf } from "@/lib/ai-usage";
import type {
  AiUsage,
  AiProviderId,
  AiSettings,
  AlertSettings,
  AuditEntry,
  CommandAction,
  ChatAnswer,
  ChatTurn,
  CollectorToken,
  Command,
  Incident,
  MetricPoint,
  MetricRange,
  Person,
  Proxy,
  ScanResult,
  Runtime,
  Site,
  SiteDetail,
  TraceStep,
  WhatsappStatus,
  WhatsappCheck,
  HistoryItem,
  HistoryPage,
  ServerUpdates,
  DeployProfile,
  Runbook,
  SiteLibraries,
  LibraryProblem,
  TimelineEvent,
  LiveActivity,
  LiveEvent,
  LiveEventState,
  AgentRunRecord,
  ClearLevel,
  ClearResult,
  Diagnosis,
  IncidentRecovery,
} from "@/types/dashboard";
import { explainRecovery, type RanAction, type RecoverySample } from "@/lib/incident-recovery";
import {
  RUN_COMMAND_COLUMNS,
  mapRunAction,
  type RunCommandRow,
  mapAgentAnswer,
  mapAgentStep,
  alertSettingsBody,
  mapAiSettings,
  mapAlertSettings,
  mapAudit,
  mapCommand,
  mapPerson,
  mapScan,
  mapIncident,
  mapDiagnosis,
  mapSeries,
  mapSite,
  mapSiteDetail,
  tokenFromVerify,
  uptimePercent,
  type ErrorLogRow,
  type ServiceRow,
  type IncidentRow,
  type SeriesRow,
  type AiSettingsRow,
  type AlertSettingsRow,
  type AskResponse,
  sslExpiresAt,
  type AuditRow,
  type PersonRow,
  type ScanRow,
  type CommandRow,
  type SiteRow,
  type SslRow,
  type StatusRow,
  type VerifyAnswer,
} from "./mappers";

const SITE_COLUMNS = "id,name,url,hostname,status,settings,environment,domain_expires_at";
const STATUS_COLUMNS = "site_id,is_up,cpu_percent,ram_percent,disk_percent,response_time_ms,http_status,updated_at";
const INCIDENT_COLUMNS = "id,site_id,type,severity,status,title,diagnosis,evidence,opened_at,resolved_at";
const ERROR_LOG_LIMIT = 10;
const INCIDENT_LIMIT = 100;

type Answer<T> = { data: T | null; error: { message: string } | null };

/** Rows of a query, or an Error with the database's message. */
function rows<T>(answer: Answer<T[]>): T[] {
  if (answer.error) throw new Error(answer.error.message);
  return answer.data ?? [];
}

function openByIncidentSite(incidents: IncidentRow[]): Map<string, IncidentRow[]> {
  const grouped = new Map<string, IncidentRow[]>();
  for (const incident of incidents) grouped.set(incident.site_id, [...(grouped.get(incident.site_id) ?? []), incident]);
  return grouped;
}

export async function listSites(): Promise<Site[]> {
  const db = getSupabase();
  const [sites, statuses, open] = await Promise.all([
    db.from("sites").select(SITE_COLUMNS).order("created_at"),
    db.from("site_status").select(STATUS_COLUMNS),
    db.from("incidents").select(INCIDENT_COLUMNS).neq("status", "resolved"),
  ]);
  // The newest certificate reading of each site (the collector reports it now and then, so most samples hold none).
  const readings = await db.from("metrics").select("site_id,ssl_days_left,collected_at").not("ssl_days_left", "is", null).order("collected_at", { ascending: false }).limit(300);
  const sslBySite = new Map<string, string | null>();
  for (const reading of readings.error ? [] : ((readings.data ?? []) as SslRow[])) {
    if (reading.site_id && !sslBySite.has(reading.site_id)) sslBySite.set(reading.site_id, sslExpiresAt(reading));
  }
  const statusBySite = new Map(rows<StatusRow>(statuses as Answer<StatusRow[]>).map((s) => [s.site_id, s]));
  const openBySite = openByIncidentSite(rows<IncidentRow>(open as Answer<IncidentRow[]>));
  const now = Date.now();
  return rows<SiteRow>(sites as Answer<SiteRow[]>).map((row) => mapSite(row, statusBySite.get(row.id), openBySite.get(row.id) ?? [], now, sslBySite.get(row.id) ?? null));
}

export async function getSite(siteId: string): Promise<SiteDetail> {
  const db = getSupabase();
  const since = new Date(Date.now() - 24 * 60 * 60_000).toISOString();
  const [site, status, open, logs, challenge, series, services, reading] = await Promise.all([

    db.from("sites").select(SITE_COLUMNS).eq("id", siteId).maybeSingle(),
    db.from("site_status").select(STATUS_COLUMNS).eq("site_id", siteId).maybeSingle(),
    db.from("incidents").select(INCIDENT_COLUMNS).eq("site_id", siteId).neq("status", "resolved"),
    db.from("error_logs").select("id,occurred_at,source,container_name,level,http_status,message").eq("site_id", siteId).order("occurred_at", { ascending: false }).limit(ERROR_LOG_LIMIT),
    db.from("domain_verifications").select("token").eq("site_id", siteId).is("verified_at", null).maybeSingle(),
    // One big bucket per day is enough for the uptime figure.
    db.rpc("site_metric_series", { p_site_id: siteId, p_since: since, p_bucket_minutes: 1440 }),
    db.from("site_services").select("name,kind,state,health,uptime_seconds,restarts,image").eq("site_id", siteId).order("name"),
    // The newest certificate reading (the collector reports it now and then, so most samples hold none).
    db.from("metrics").select("ssl_days_left,collected_at").eq("site_id", siteId).not("ssl_days_left", "is", null).order("collected_at", { ascending: false }).limit(1),
  ]);

  if (site.error) throw new Error(site.error.message);
  if (!site.data) throw new Error("Site not found");
  if (status.error) throw new Error(status.error.message);
  if (challenge.error) throw new Error(challenge.error.message);

  return mapSiteDetail(
    site.data as SiteRow,
    (status.data as StatusRow | null) ?? undefined,
    rows<IncidentRow>(open as Answer<IncidentRow[]>),
    rows<ErrorLogRow>(logs as Answer<ErrorLogRow[]>),
    (challenge.data as { token: string } | null) ?? null,
    uptimePercent(rows<SeriesRow>(series as Answer<SeriesRow[]>)),
    Date.now(),
    rows<ServiceRow>(services as Answer<ServiceRow[]>),
    reading.error ? null : sslExpiresAt((reading.data as SslRow[] | null)?.[0]),
  );
}

export async function getMetrics(siteId: string, range: MetricRange): Promise<MetricPoint[]> {
  const { minutes, stepMinutes } = RANGE_SETTINGS[range];
  const since = new Date(Date.now() - minutes * 60_000).toISOString();
  const answer = await getSupabase().rpc("site_metric_series", { p_site_id: siteId, p_since: since, p_bucket_minutes: stepMinutes });
  return mapSeries(rows<SeriesRow>(answer as Answer<SeriesRow[]>));
}

async function siteNames(): Promise<Map<string, string>> {
  const answer = await getSupabase().from("sites").select("id,name");
  return new Map(rows<{ id: string; name: string }>(answer as Answer<{ id: string; name: string }[]>).map((s) => [s.id, s.name]));
}

export async function listIncidents(): Promise<Incident[]> {
  const [incidents, names] = await Promise.all([
    getSupabase().from("incidents").select(INCIDENT_COLUMNS).order("opened_at", { ascending: false }).limit(INCIDENT_LIMIT),
    siteNames(),
  ]);
  return rows<IncidentRow>(incidents as Answer<IncidentRow[]>).map((row) => mapIncident(row, names.get(row.site_id) ?? "Unknown site"));
}

export async function getIncident(incidentId: string): Promise<Incident> {
  const [incident, names] = await Promise.all([
    getSupabase().from("incidents").select(INCIDENT_COLUMNS).eq("id", incidentId).maybeSingle(),
    siteNames(),
  ]);
  if (incident.error) throw new Error(incident.error.message);
  if (!incident.data) throw new Error("Incident not found");
  const row = incident.data as IncidentRow;
  return mapIncident(row, names.get(row.site_id) ?? "Unknown site");
}

// ---- adding a site (the real API: DNS TXT proof of ownership)

/** Add a hostname. The site stays pending until its TXT record is verified. */
export async function addSite(hostname: string, runtime: Runtime = "docker", proxy: Proxy = "none"): Promise<SiteDetail> {
  try {
    const created = await apiFetch<{ site_id: string }>("/sites", { method: "POST", body: { hostname, runtime, proxy } });
    return await getSite(created.site_id);
  } catch (error) {
    if (error instanceof ApiError && error.status === 403) {
      throw new Error("You have reached the limit of sites for your account.");
    }
    throw error;
  }
}

/** Check the DNS record. Returns the collector token, which is shown only this once. */
export async function verifySite(siteId: string): Promise<CollectorToken> {
  try {
    const answer = await apiFetch<VerifyAnswer>(`/sites/${siteId}/verify`, { method: "POST" });
    return { token: tokenFromVerify(answer) };
  } catch (error) {
    if (error instanceof ApiError && error.status === 409 && /challenge/i.test(error.message)) {
      // The record expired. Ask for a fresh one so the screen shows the new value.
      await apiFetch(`/sites/${siteId}/challenge`, { method: "POST" });
      throw new Error("The old record expired. Add the new TXT record shown on this page, then check again.");
    }
    throw error;
  }
}

/** For a suspended site: ask for a fresh TXT record to publish, then the verify screen shows it. */
export async function startReverify(siteId: string): Promise<void> {
  await apiFetch(`/sites/${siteId}/challenge`, { method: "POST" });
}

// ---- not connected yet

// ---- action requests, approvals and the audit log

const COMMAND_COLUMNS = "id,site_id,incident_id,action,target,params,status,reason,requested_at,expires_at,decided_at,decided_via,decided_by";
const AUDIT_COLUMNS = "id,site_id,created_at,event,actor,details";
const COMMAND_LIMIT = 100;
const AUDIT_LIMIT = 200;

export async function listCommands(): Promise<Command[]> {
  const [commands, names] = await Promise.all([
    getSupabase().from("commands").select(COMMAND_COLUMNS).order("requested_at", { ascending: false }).limit(COMMAND_LIMIT),
    siteNames(),
  ]);
  return rows<CommandRow>(commands as Answer<CommandRow[]>).map((row) => mapCommand(row, names.get(row.site_id) ?? "Unknown site"));
}

export async function listAudit(): Promise<AuditEntry[]> {
  const [entries, names] = await Promise.all([
    getSupabase().from("audit_log").select(AUDIT_COLUMNS).order("created_at", { ascending: false }).limit(AUDIT_LIMIT),
    siteNames(),
  ]);
  return rows<AuditRow>(entries as Answer<AuditRow[]>).map((row) => mapAudit(row, names.get(row.site_id) ?? "Unknown site"));
}

async function asCommand(row: CommandRow): Promise<Command> {
  return mapCommand(row, (await siteNames()).get(row.site_id) ?? "Unknown site");
}

/** The owner approves or rejects. The API checks the rules again and the site's settings may have changed since the request. */
export async function decideCommand(commandId: string, decision: "approve" | "reject"): Promise<Command> {
  return asCommand(await apiFetch<CommandRow>(`/commands/${commandId}/${decision}`, { method: "POST" }));
}

/** Ask for an action with a button. It is only a request: nothing runs until it is approved. */
export async function requestAction(siteId: string, action: CommandAction, target: string): Promise<Command> {
  return asCommand(await apiFetch<CommandRow>("/commands", { method: "POST", body: { site_id: siteId, action, target } }));
}

/** Actions are off until the owner turns them on, and an action may only touch names on the allowed list. */
export async function setActionsEnabled(siteId: string, enabled: boolean): Promise<Site> {
  await apiFetch(`/sites/${siteId}/settings`, { method: "POST", body: { actions_enabled: enabled } });
  return getSite(siteId);
}

/** The second switch, for redeploy and rollback only. */
export async function setDeploysEnabled(siteId: string, enabled: boolean): Promise<Site> {
  await apiFetch(`/sites/${siteId}/settings`, { method: "POST", body: { deploys_enabled: enabled } });
  return getSite(siteId);
}

/** The switch that lets the assistant read the website's code (read only; the collector must also allow it). */
export async function setCodeAccess(siteId: string, enabled: boolean): Promise<Site> {
  await apiFetch(`/sites/${siteId}/settings`, { method: "POST", body: { code_access: enabled } });
  return getSite(siteId);
}

/** Pause the collector to save database space: the API answers it but stores nothing until it is resumed. */
export async function setCollectorPaused(siteId: string, paused: boolean): Promise<Site> {
  await apiFetch(`/sites/${siteId}/settings`, { method: "POST", body: { collector_paused: paused } });
  return getSite(siteId);
}

/** Frees database space. The login always stays; "data" keeps the sites and settings, "everything" deletes the sites too. */
export async function clearData(level: ClearLevel, confirm: string): Promise<ClearResult> {
  return apiFetch<ClearResult>("/account/clear-data", { method: "POST", body: { level, confirm } });
}

export async function setAllowedTargets(siteId: string, targets: string[]): Promise<Site> {
  await apiFetch(`/sites/${siteId}/settings`, { method: "POST", body: { allowed_targets: targets } });
  return getSite(siteId);
}

// ---- the agent

/** Ask the agent about a site (the only active site when none is given). The key and the model stay on the server. */
export async function askAgent(question: string, siteId?: string, history?: ChatTurn[]): Promise<ChatAnswer> {
  const response = await apiFetch<AskResponse>("/agent/ask", {
    method: "POST",
    body: { question, ...(siteId ? { site_id: siteId } : {}), ...(history?.length ? { history } : {}) },
  });
  return mapAgentAnswer(response, new Date().toISOString());
}

/**
 * Like `askAgent`, but `onStep` is called with each step as the agent takes it, so the chat can show progress.
 * The answer is the one the server sends at the end; if the stream stops before it, that is an error, never a half answer.
 */
export async function askAgentStreaming(question: string, siteId: string | undefined, onStep?: (step: TraceStep) => void, history?: ChatTurn[]): Promise<ChatAnswer> {
  let answer: ChatAnswer | null = null;
  let failure: string | null = null;
  await apiStream("/agent/ask/stream", { question, ...(siteId ? { site_id: siteId } : {}), ...(history?.length ? { history } : {}) }, (event) => {
    let data: unknown;
    try {
      data = JSON.parse(event.data);
    } catch {
      return; // a line that is not JSON is skipped
    }
    if (event.event === "step") {
      const step = mapAgentStep(data as AskResponse["steps"][number], new Date().toISOString());
      if (step) onStep?.(step);
    } else if (event.event === "done") {
      answer = mapAgentAnswer(data as AskResponse, new Date().toISOString());
    } else if (event.event === "error") {
      failure = typeof (data as { message?: unknown }).message === "string" ? (data as { message: string }).message : "The assistant could not answer just now.";
    }
  });
  if (failure) throw new Error(failure);
  if (!answer) throw new Error("The answer was cut off. Please ask again.");
  return answer;
}

/** A new collector token. The old one stops working at once; the new one is shown once and cannot be shown again. */
export async function rotateToken(siteId: string): Promise<CollectorToken> {
  const answer = await apiFetch<{ collector_token: string }>(`/sites/${siteId}/rotate-token`, { method: "POST" });
  return { token: answer.collector_token };
}

// ---- looking at a site now

/** One site, looked at from outside by the WatchDog server (the collector looks from inside every 30 seconds). */
export async function scanSite(siteId: string): Promise<ScanResult> {
  return mapScan(await apiFetch<ScanRow>(`/sites/${siteId}/scan`, { method: "POST" }));
}

export async function scanAll(): Promise<ScanResult[]> {
  const answer = await apiFetch<{ results: ScanRow[] }>("/sites/scan", { method: "POST" });
  return answer.results.map(mapScan);
}

// ---- removing a site

/** Delete a site and everything stored for it. The API wants the host name typed out, so the right one is sent with the id. */
export async function removeSite(siteId: string): Promise<void> {
  const found = await getSupabase().from("sites").select("hostname").eq("id", siteId).maybeSingle();
  if (found.error) throw new Error(found.error.message);
  if (!found.data) throw new Error("Site not found");
  const hostname = (found.data as { hostname: string }).hostname;
  await apiFetch(`/sites/${siteId}?confirm=${encodeURIComponent(hostname)}`, { method: "DELETE" });
}

// ---- alert settings

export async function getAiSettings(): Promise<AiSettings> {
  return mapAiSettings(await apiFetch<AiSettingsRow>("/settings/ai"));
}

export async function saveAiSettings(provider: AiProviderId, model: string): Promise<AiSettings> {
  const name = model.trim();
  if (!/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,79}$/.test(name)) throw new Error("The model name can only have letters, digits and . _ : / - (up to 80 characters).");
  return mapAiSettings(await apiFetch<AiSettingsRow>("/settings/ai", { method: "PUT", body: { provider, model: name } }));
}

export async function getSettings(): Promise<AlertSettings> {
  return mapAlertSettings(await apiFetch<AlertSettingsRow>("/settings/alerts"));
}

export async function saveSettings(next: AlertSettings): Promise<AlertSettings> {
  return mapAlertSettings(await apiFetch<AlertSettingsRow>("/settings/alerts", { method: "PUT", body: alertSettingsBody(next) }));
}

// ---- people and their WhatsApp numbers

export async function listPeople(): Promise<Person[]> {
  return (await apiFetch<PersonRow[]>("/people")).map(mapPerson);
}

export async function addPerson(input: { name: string; phone: string }): Promise<Person> {
  return mapPerson(await apiFetch<PersonRow>("/people", { method: "POST", body: input }));
}

export async function removePerson(personId: string): Promise<void> {
  await apiFetch(`/people/${personId}`, { method: "DELETE" });
}

/** Change a person's name or WhatsApp number (a number that is typed in counts as confirmed). */
export async function updatePerson(personId: string, changes: { name?: string; phone?: string }): Promise<Person> {
  const body = { ...(changes.name !== undefined ? { name: changes.name } : {}), ...(changes.phone !== undefined ? { phone: changes.phone } : {}) };
  return mapPerson(await apiFetch<PersonRow>(`/people/${personId}`, { method: "PATCH", body }));
}

// ---- WhatsApp

type WhatsappRow = {
  can_send: boolean;
  can_receive: boolean;
  business_number: string | null;
  chat_link: string | null;
  last_problem?: string | null;
  people: { name: string; phone: string; kind: string; verified: boolean; is_self: boolean; window_open: boolean; window_closes_at: string | null }[];
  messages: { id: string; direction: string; phone: string; text: string | null; type: string; status: string | null; at: string }[];
};

export async function getWhatsappStatus(): Promise<WhatsappStatus> {
  const row = await apiFetch<WhatsappRow>("/whatsapp/status");
  return {
    canSend: row.can_send === true,
    canReceive: row.can_receive === true,
    businessNumber: row.business_number ?? null,
    chatLink: row.chat_link ?? null,
    lastProblem: row.last_problem ?? null,
    people: (row.people ?? []).map((p) => ({
      name: p.name,
      phone: p.phone,
      kind: p.kind === "owner" ? "owner" : "contact",
      verified: p.verified === true,
      isSelf: p.is_self === true,
      windowOpen: p.window_open === true,
      windowClosesAt: p.window_closes_at ?? null,
    })),
    messages: (row.messages ?? []).map((m) => ({ id: m.id, direction: m.direction === "in" ? "in" : "out", phone: m.phone, text: m.text, type: m.type, status: m.status, at: m.at })),
  };
}

/** A test message to the logged in owner's own number (plain text; only while their 24 hour window is open). */
export async function sendWhatsappTest(): Promise<void> {
  await apiFetch("/whatsapp/test", { method: "POST" });
}

// ---- saved chat history, the story of an incident, and the server's package updates

type HistoryRow = { id: string; source: string; direction: string; text: string | null; kind: string; status: string | null; phone: string | null; site?: string | null; at: string };

/** The saved conversations (WhatsApp and the dashboard chat), newest first; `before` asks for older ones. */
export async function getChatHistory(limit = 30, before?: string): Promise<HistoryPage> {
  const query = `?limit=${limit}${before ? `&before=${encodeURIComponent(before)}` : ""}`;
  const body = await apiFetch<{ items: HistoryRow[]; next_before: string | null }>(`/whatsapp/history${query}`);
  const items: HistoryItem[] = (body.items ?? []).map((i) => ({
    id: i.id,
    source: i.source === "whatsapp" ? "whatsapp" : "dashboard",
    direction: i.direction === "in" ? "in" : "out",
    text: i.text,
    kind: i.kind,
    status: i.status,
    phone: i.phone,
    site: i.site ?? null,
    at: i.at,
  }));
  return { items, nextBefore: body.next_before ?? null };
}

type CommandHistoryRow = {
  id: string; action: string; target: string; status: string; reason: string | null; requested_by: string | null;
  requested_at: string; decided_at: string | null; decided_via: string | null; started_at: string | null; finished_at: string | null;
  expires_at: string; result: { message?: unknown } | null; error: string | null;
};

const ONE_LINE = 300;
const oneLine = (value: unknown): string | null => (typeof value === "string" && value.trim() ? value.replace(/\s+/g, " ").trim().slice(0, ONE_LINE) : null);

/** The whole story of one incident from what is saved: when it opened, what the agent looked at, every request and what came of it, how it ended. */
export async function getIncidentTimeline(incidentId: string): Promise<TimelineEvent[]> {
  const db = getSupabase();
  const [incident, runs, commands] = await Promise.all([
    db.from("incidents").select("id,type,title,status,opened_at,resolved_at").eq("id", incidentId).maybeSingle(),
    db.from("agent_runs").select("id,input,reply,outcome,started_at,finished_at,channel").eq("incident_id", incidentId).order("started_at"),
    db.from("commands").select("id,action,target,status,reason,requested_by,requested_at,decided_at,decided_via,started_at,finished_at,expires_at,result,error").eq("incident_id", incidentId).order("requested_at"),
  ]);
  if (incident.error) throw new Error(incident.error.message);
  if (!incident.data) throw new Error("Incident not found");
  const row = incident.data as { id: string; type: string; title: string; status: string; opened_at: string; resolved_at: string | null };
  const events: TimelineEvent[] = [{ id: "opened", at: row.opened_at, kind: "opened", title: "The incident opened", detail: oneLine(row.title) }];

  for (const run of ((runs.data ?? []) as { id: string; input: string; reply: string | null; outcome: string | null; started_at: string; finished_at: string | null }[])) {
    events.push({ id: `run-${run.id}`, at: run.started_at, kind: "agent", title: "The agent looked into it", detail: oneLine(run.reply) ?? oneLine(run.input) });
  }

  const ran: CommandHistoryRow[] = [];
  for (const c of ((commands.data ?? []) as CommandHistoryRow[])) {
    const what = `${c.action.replace(/_/g, " ")} on ${c.target}`;
    events.push({ id: `req-${c.id}`, at: c.requested_at, kind: "requested", title: `${c.requested_by === "owner" ? "You asked for" : "The agent asked you to approve"}: ${what}`, detail: oneLine(c.reason) });
    if (c.status === "rejected") events.push({ id: `rej-${c.id}`, at: c.decided_at ?? c.requested_at, kind: "rejected", title: `Rejected${c.decided_via ? ` on ${c.decided_via}` : ""}: ${what}`, detail: "Nothing was run." });
    else if (c.status === "expired") events.push({ id: `exp-${c.id}`, at: c.expires_at, kind: "expired", title: `Nobody answered in time: ${what}`, detail: "Nothing was run." });
    else if (c.decided_at) events.push({ id: `app-${c.id}`, at: c.decided_at, kind: "approved", title: `Approved${c.decided_via ? ` on ${c.decided_via}` : ""}: ${what}`, detail: null });
    if (c.status === "done") {
      ran.push(c);
      events.push({ id: `run-${c.id}`, at: c.finished_at ?? c.started_at ?? c.requested_at, kind: "ran", title: `It ran: ${what}`, detail: oneLine(c.result?.message) ?? "The collector ran it and checked that the site answered." });
    } else if (c.status === "failed") {
      events.push({ id: `fail-${c.id}`, at: c.finished_at ?? c.started_at ?? c.requested_at, kind: "failed", title: `It did not work: ${what}`, detail: oneLine(c.error) });
    }
  }

  if (row.resolved_at) {
    const how = ran.length > 0 ? `After the approved action (${ran.map((c) => `${c.action.replace(/_/g, " ")} on ${c.target}`).join(", ")}).` : "No action was run by WatchDog: it cleared on its own or was fixed outside WatchDog.";
    events.push({ id: "resolved", at: row.resolved_at, kind: "resolved", title: "Resolved", detail: how });
  }
  return events.sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
}

/** Every time the agent investigated this incident (newest first), with all its steps and tools. */
export async function getIncidentRuns(incidentId: string): Promise<AgentRunRecord[]> {
  return listAgentRuns(10, incidentId);
}

/** Ask the agent to investigate the incident now: it runs its tools, ranks the causes, and the diagnosis is saved on the incident. */
export async function diagnoseIncident(incidentId: string): Promise<{ diagnosis: Diagnosis | null; runId: string | null; outcome: string; reply: string }> {
  const answer = await apiFetch<{ diagnosis: unknown; run_id: string | null; outcome: string; reply: string }>(`/incidents/${incidentId}/diagnose`, { method: "POST" });
  return { diagnosis: mapDiagnosis(answer.diagnosis), runId: answer.run_id, outcome: answer.outcome, reply: answer.reply };
}

/** How the incident ended: an action that ran, or the readings around the end (see explainRecovery). Null while it is open. */
export async function getIncidentRecovery(incidentId: string): Promise<IncidentRecovery | null> {
  const db = getSupabase();
  const incident = await db.from("incidents").select("site_id,type,evidence,opened_at,resolved_at").eq("id", incidentId).maybeSingle();
  if (incident.error) throw new Error(incident.error.message);
  const row = incident.data as { site_id: string; type: string; evidence: unknown; opened_at: string; resolved_at: string | null } | null;
  if (!row || !row.resolved_at) return null;
  const end = Date.parse(row.resolved_at);
  const from = new Date(Math.max(Date.parse(row.opened_at), end - 30 * 60_000)).toISOString();
  const to = new Date(end + 30 * 60_000).toISOString();
  const [metrics, commands] = await Promise.all([
    db.from("metrics").select("collected_at,cpu_percent,ram_percent,disk_percent,response_time_ms,is_up").eq("site_id", row.site_id).gte("collected_at", from).lte("collected_at", to).order("collected_at").limit(400),
    db.from("commands").select("action,target,status,finished_at,result").eq("incident_id", incidentId).eq("status", "done"),
  ]);
  type MetricRow = { collected_at: string; cpu_percent: number | null; ram_percent: number | null; disk_percent: number | null; response_time_ms: number | null; is_up: boolean | null };
  const samples: RecoverySample[] = ((metrics.data ?? []) as MetricRow[]).map((m) => ({
    at: m.collected_at, cpu: m.cpu_percent, ram: m.ram_percent, disk: m.disk_percent, responseMs: m.response_time_ms, up: m.is_up,
  }));
  type RanRow = { action: string; target: string; finished_at: string | null; result: { message?: unknown } | null };
  const ran: RanAction[] = ((commands.data ?? []) as RanRow[]).map((c) => ({
    action: c.action, target: c.target, finishedAt: c.finished_at, message: oneLine(c.result?.message),
  }));
  return explainRecovery({ type: row.type, evidence: row.evidence, resolvedAt: row.resolved_at }, samples, ran);
}

/** What the collector last reported about package updates, or null when it has not reported yet. */
export async function getServerUpdates(siteId: string): Promise<ServerUpdates | null> {
  const { data, error } = await getSupabase().from("site_updates").select("upgradable,security,reboot_required,packages,os,reported_at").eq("site_id", siteId).maybeSingle();
  if (error) throw new Error(error.message);
  if (!data) return null;
  const row = data as { upgradable: number; security: number; reboot_required: boolean; packages: unknown; os: string | null; reported_at: string };
  return {
    upgradable: row.upgradable, security: row.security, restartNeeded: row.reboot_required === true,
    packages: Array.isArray(row.packages) ? row.packages.filter((p): p is string => typeof p === "string") : [], os: row.os, reportedAt: row.reported_at,
  };
}

/** Test the WhatsApp access token and phone number id with Meta (nothing is sent). */
export async function checkWhatsapp(): Promise<WhatsappCheck> {
  const row = await apiFetch<{ ok: boolean; problem: string | null }>("/whatsapp/check");
  return { ok: row.ok === true, problem: row.problem ?? null };
}

const SEVERITY_WORDS: LibraryProblem["severity"][] = ["CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN"];

/** The website's libraries and the known security problems found in them, or null when the collector has not reported any yet. */
export async function getSiteLibraries(siteId: string): Promise<SiteLibraries | null> {
  const { data, error } = await getSupabase().from("site_libraries").select("projects,package_count,truncated,scanned_at,reported_at,vulnerabilities").eq("site_id", siteId).maybeSingle();
  if (error) throw new Error(error.message);
  if (!data) return null;
  const row = data as { projects: unknown; package_count: number; truncated: boolean; scanned_at: string | null; reported_at: string; vulnerabilities: unknown };
  const problems = (Array.isArray(row.vulnerabilities) ? row.vulnerabilities : []).flatMap((v): LibraryProblem[] => {
    const f = v as Record<string, unknown>;
    if (typeof f?.package !== "string" || typeof f.version !== "string" || typeof f.id !== "string") return [];
    return [{
      id: f.id, package: f.package, version: f.version,
      severity: SEVERITY_WORDS.find((w) => w === f.severity) ?? "UNKNOWN",
      fixedIn: typeof f.fixed_in === "string" ? f.fixed_in : null, summary: typeof f.summary === "string" ? f.summary : null,
    }];
  });
  const names = (Array.isArray(row.projects) ? row.projects : []).flatMap((p) => (typeof (p as { name?: unknown })?.name === "string" ? [(p as { name: string }).name] : []));
  return { projects: names, count: row.package_count, truncated: row.truncated === true, checkedAt: row.scanned_at, reportedAt: row.reported_at, problems };
}

/** How the app is deployed on the server and what WatchDog can run after an approval, or null when the collector has not learned it yet. */
export async function getDeployProfile(siteId: string): Promise<DeployProfile | null> {
  const { data, error } = await getSupabase().from("site_runbooks").select("projects,runbooks,reported_at").eq("site_id", siteId).maybeSingle();
  if (error) throw new Error(error.message);
  if (!data) return null;
  const row = data as { projects: unknown; runbooks: unknown; reported_at: string };
  const runbooks = (Array.isArray(row.runbooks) ? row.runbooks : []).flatMap((r): Runbook[] => {
    const x = r as Record<string, unknown>;
    if (typeof x?.target !== "string" || (x.kind !== "app" && x.kind !== "service") || !Array.isArray(x.actions)) return [];
    const actions = x.actions.filter((a): a is "redeploy" | "rollback" => a === "redeploy" || a === "rollback");
    const commands = (x.commands ?? {}) as Record<string, unknown>;
    const lines = (key: string): string[] => (Array.isArray(commands[key]) ? (commands[key] as unknown[]).filter((c): c is string => typeof c === "string") : []);
    return [{ target: x.target, kind: x.kind, actions, commands: { redeploy: lines("redeploy"), rollback: lines("rollback") }, project: typeof x.project === "string" ? x.project : "" }];
  });
  const projects = (Array.isArray(row.projects) ? row.projects : []).flatMap((p) => {
    const x = p as Record<string, unknown>;
    if (typeof x?.name !== "string" || typeof x.folder !== "string") return [];
    const git = x.git as { branch?: unknown; commit?: unknown; dirty?: unknown } | null;
    return [{
      name: x.name, folder: x.folder, services: Array.isArray(x.services) ? x.services.filter((s): s is string => typeof s === "string") : [],
      git: git ? { branch: typeof git.branch === "string" ? git.branch : "", commit: typeof git.commit === "string" ? git.commit : "", dirty: git.dirty === true } : null,
    }];
  });
  return { projects, runbooks, learnedAt: row.reported_at };
}

// ---- live activity: what the agent, its tools, the collector and the actions are doing right now

const RUN_WORDS: Record<string, string> = {
  answered: "Agent answered", unsure: "Agent is not sure", refused: "Agent declined", action_proposed: "Agent asked for your approval",
  step_limit: "Agent reached its step limit", error: "Agent hit an error",
};
const COMMAND_STATE: Record<string, LiveEventState> = { pending: "waiting", approved: "waiting", running: "running", done: "done", failed: "failed", rejected: "failed", expired: "failed" };

/** A query that may fail on its own (a table not migrated yet) without taking the whole panel down. */
async function optional<T>(query: PromiseLike<{ data: unknown; error: { message: string } | null }>): Promise<T[]> {
  try {
    const answer = await query;
    return answer.error ? [] : ((answer.data as T[] | null) ?? []);
  } catch {
    return [];
  }
}

export async function getLiveActivity(): Promise<LiveActivity> {
  const db = getSupabase();
  type Run = { id: string; site_id: string; channel: string; input: string; status: string; outcome: string | null; started_at: string; finished_at: string | null };
  type Step = { id: number; run_id: string; step_type: string; tool_name: string | null; result_summary: string | null; duration_ms: number | null; created_at: string };
  type Probe = { id: string; site_id: string; probe: string; status: string; error: string | null; created_at: string; finished_at: string | null };
  type Cmd = { id: string; site_id: string; action: string; target: string; status: string; error: string | null; requested_at: string; started_at: string | null; finished_at: string | null };
  type Beat = { site_id: string; is_up: boolean | null; cpu_percent: number | null; ram_percent: number | null; response_time_ms: number | null; updated_at: string | null };

  const [runs, steps, probes, cmds, beats, names] = await Promise.all([
    optional<Run>(db.from("agent_runs").select("id,site_id,channel,input,status,outcome,started_at,finished_at").order("started_at", { ascending: false }).limit(10)),
    optional<Step>(db.from("agent_steps").select("id,run_id,step_type,tool_name,result_summary,duration_ms,created_at").eq("step_type", "tool").order("created_at", { ascending: false }).limit(40)),
    optional<Probe>(db.from("live_reads").select("id,site_id,probe,status,error,created_at,finished_at").order("created_at", { ascending: false }).limit(12)),
    optional<Cmd>(db.from("commands").select("id,site_id,action,target,status,error,requested_at,started_at,finished_at").order("requested_at", { ascending: false }).limit(8)),
    optional<Beat>(db.from("site_status").select(STATUS_COLUMNS)),
    siteNames(),
  ]);
  const site = (id: string) => names.get(id) ?? null;
  const runSite = new Map(runs.map((r) => [r.id, r.site_id]));
  const ms = (from: string, to: string | null) => (to ? Math.max(0, Date.parse(to) - Date.parse(from)) : null);

  const events: LiveEvent[] = [
    ...runs.map((r): LiveEvent => ({
      id: `run-${r.id}`, at: r.finished_at ?? r.started_at, kind: "agent", runId: r.id,
      state: r.status === "running" ? "running" : r.status === "failed" ? "failed" : "done",
      title: r.status === "running" ? "Agent is investigating" : RUN_WORDS[r.outcome ?? ""] ?? "Agent finished",
      detail: `${r.channel === "whatsapp" ? "WhatsApp" : r.channel === "incident" ? "Incident" : "Chat"}: ${r.input.slice(0, 120)}`,
      site: site(r.site_id), durationMs: ms(r.started_at, r.finished_at),
    })),
    ...steps.map((s): LiveEvent => ({
      id: `step-${s.id}`, at: s.created_at, kind: "tool", runId: s.run_id, state: "done",
      title: s.tool_name ?? "tool", detail: s.result_summary ?? "", site: site(runSite.get(s.run_id) ?? ""), durationMs: s.duration_ms,
    })),
    ...probes.map((p): LiveEvent => ({
      id: `probe-${p.id}`, at: p.finished_at ?? p.created_at, kind: "probe",
      state: p.status === "done" ? "done" : p.status === "failed" || p.status === "expired" ? "failed" : p.status === "running" ? "running" : "waiting",
      title: p.probe, detail: p.error ?? (p.status === "done" ? "answered" : p.status === "pending" ? "waiting for the collector" : p.status), site: site(p.site_id),
      durationMs: ms(p.created_at, p.finished_at),
    })),
    ...cmds.map((c): LiveEvent => ({
      id: `cmd-${c.id}`, at: c.finished_at ?? c.started_at ?? c.requested_at, kind: "command", state: COMMAND_STATE[c.status] ?? "waiting",
      title: c.action.replace(/_/g, " ") + (c.action === "run_command" || c.action === "write_file" ? "" : ` ${c.target}`),
      detail: c.error ?? (c.status === "pending" ? "waiting for your approval" : c.status), site: site(c.site_id),
    })),
  ].sort((a, b) => Date.parse(b.at) - Date.parse(a.at));

  return {
    events,
    beats: beats.map((b) => ({ siteId: b.site_id, site: site(b.site_id) ?? "site", at: b.updated_at, cpu: b.cpu_percent, ram: b.ram_percent, responseMs: b.response_time_ms, up: b.is_up })),
  };
}

// ---- the record of every message: agent runs and their steps

type RunRow = {
  id: string; site_id: string; channel: string; input: string; reply?: string | null; status: string; outcome: string | null; error: string | null;
  prompt_tokens: number | null; completion_tokens: number | null; cost_usd: number | string | null; started_at: string; finished_at: string | null;
  provider?: string | null; model?: string | null;
};
type StepRow = { run_id: string; step_index: number; step_type: string; tool_name: string | null; tool_args: unknown; result_summary: string | null; duration_ms: number | null; created_at: string };

function mapRun(row: RunRow, names: Map<string, string>, steps: StepRow[], commands: RunCommandRow[] = []): AgentRunRecord {
  return {
    id: row.id, site: names.get(row.site_id) ?? null,
    channel: row.channel === "whatsapp" || row.channel === "incident" ? row.channel : "web",
    input: row.input, reply: row.reply ?? null,
    status: row.status === "running" ? "running" : row.status === "failed" ? "failed" : "completed",
    outcome: row.outcome, error: row.error,
    promptTokens: row.prompt_tokens ?? 0, completionTokens: row.completion_tokens ?? 0, costUsd: Number(row.cost_usd ?? 0) || 0,
    provider: providerOf(row.provider, row.model), model: row.model ?? null,
    startedAt: row.started_at, finishedAt: row.finished_at,
    steps: steps
      .filter((s) => s.run_id === row.id)
      .sort((a, b) => a.step_index - b.step_index)
      .map((s) => {
        const role = roleOf(s.step_type, s.tool_name);
        return {
          index: s.step_index, type: s.step_type, agent: role.agent, by: role.by, tool: s.tool_name,
          args: s.tool_args && typeof s.tool_args === "object" && !Array.isArray(s.tool_args) ? (s.tool_args as Record<string, unknown>) : null,
          summary: s.result_summary ?? "", durationMs: s.duration_ms, at: s.created_at,
        };
      }),
    actions: commands.filter((c) => c.run_id === row.id).map(mapRunAction).sort((a, b) => Date.parse(a.requestedAt) - Date.parse(b.requestedAt)),
  };
}

const RUN_COLUMNS = "id,site_id,channel,input,reply,status,outcome,error,prompt_tokens,completion_tokens,cost_usd,started_at,finished_at";
const STEP_COLUMNS = "run_id,step_index,step_type,tool_name,tool_args,result_summary,duration_ms,created_at";

/** The latest messages and what the agent did for each (newest first), with all their steps. */
export async function listAgentRuns(limit = 40, incidentId?: string): Promise<AgentRunRecord[]> {
  const db = getSupabase();
  const [runs, names] = await Promise.all([
    withModelColumns<RunRow>((model) => {
      const ask = db.from("agent_runs").select(RUN_COLUMNS + model);
      return (incidentId ? ask.eq("incident_id", incidentId) : ask).order("started_at", { ascending: false }).limit(limit);
    }),
    siteNames(),
  ]);
  if (runs.length === 0) return [];
  const ids = runs.map((r) => r.id);
  const [stepsAnswer, commands] = await Promise.all([
    db.from("agent_steps").select(STEP_COLUMNS).in("run_id", ids).order("step_index").limit(2000),
    optional<RunCommandRow>(db.from("commands").select(RUN_COMMAND_COLUMNS).in("run_id", ids).limit(500)),
  ]);
  const steps = rows<StepRow>(stepsAnswer as Answer<StepRow[]>);
  return runs.map((r) => mapRun(r, names, steps, commands));
}

/**
 * Asks with the provider and model columns (migration 0049) and, when the database does not have them yet, asks again without them,
 * so the page still works before the migration is pushed.
 */
async function withModelColumns<T>(ask: (modelColumns: string) => PromiseLike<unknown>): Promise<T[]> {
  const first = (await ask(",provider,model")) as Answer<T[]>;
  if (!first.error) return first.data ?? [];
  return rows<T>((await ask("")) as Answer<T[]>);
}

// ---- the language model's use: tokens and cost per provider and model

/** How many runs the usage page reads at most (the newest first). */
const USAGE_LIMIT = 5000;

export async function getAiUsage(days = 30): Promise<AiUsage> {
  const db = getSupabase();
  const since = new Date(Date.now() - days * 86_400_000).toISOString();
  const [list, current] = await Promise.all([
    withModelColumns<RunRow>((model) =>
      db.from("agent_runs").select("channel,status,prompt_tokens,completion_tokens,cost_usd,started_at" + model).gte("started_at", since).order("started_at", { ascending: false }).limit(USAGE_LIMIT),
    ),
    getAiSettings().then((s) => ({ provider: s.provider, model: s.model })).catch(() => null),
  ]);
  return {
    days,
    current,
    rows: list.map((r) => ({
      at: r.started_at,
      provider: providerOf(r.provider, r.model),
      model: r.model ?? null,
      channel: r.channel === "whatsapp" || r.channel === "incident" ? r.channel : "web",
      failed: r.status === "failed",
      promptTokens: r.prompt_tokens ?? 0,
      completionTokens: r.completion_tokens ?? 0,
      costUsd: Number(r.cost_usd ?? 0) || 0,
    })),
  };
}
