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
import type {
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
  PhoneCodeSent,
  Proxy,
  ScanResult,
  Runtime,
  Site,
  SiteDetail,
  TraceStep,
  WhatsappStatus,
} from "@/types/dashboard";
import {
  mapAgentAnswer,
  mapAgentStep,
  alertSettingsBody,
  mapAlertSettings,
  mapAudit,
  mapCommand,
  mapPerson,
  mapScan,
  mapIncident,
  mapSeries,
  mapSite,
  mapSiteDetail,
  tokenFromVerify,
  uptimePercent,
  type ErrorLogRow,
  type ServiceRow,
  type IncidentRow,
  type SeriesRow,
  type AlertSettingsRow,
  type AskResponse,
  type AuditRow,
  type PersonRow,
  type ScanRow,
  type CommandRow,
  type SiteRow,
  type StatusRow,
  type VerifyAnswer,
} from "./mappers";

const SITE_COLUMNS = "id,name,url,hostname,status,settings,environment";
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
  const statusBySite = new Map(rows<StatusRow>(statuses as Answer<StatusRow[]>).map((s) => [s.site_id, s]));
  const openBySite = openByIncidentSite(rows<IncidentRow>(open as Answer<IncidentRow[]>));
  const now = Date.now();
  return rows<SiteRow>(sites as Answer<SiteRow[]>).map((row) => mapSite(row, statusBySite.get(row.id), openBySite.get(row.id) ?? [], now));
}

export async function getSite(siteId: string): Promise<SiteDetail> {
  const db = getSupabase();
  const since = new Date(Date.now() - 24 * 60 * 60_000).toISOString();
  const [site, status, open, logs, challenge, series, services] = await Promise.all([
    db.from("sites").select(SITE_COLUMNS).eq("id", siteId).maybeSingle(),
    db.from("site_status").select(STATUS_COLUMNS).eq("site_id", siteId).maybeSingle(),
    db.from("incidents").select(INCIDENT_COLUMNS).eq("site_id", siteId).neq("status", "resolved"),
    db.from("error_logs").select("id,occurred_at,source,container_name,level,http_status,message").eq("site_id", siteId).order("occurred_at", { ascending: false }).limit(ERROR_LOG_LIMIT),
    db.from("domain_verifications").select("token").eq("site_id", siteId).is("verified_at", null).maybeSingle(),
    // One big bucket per day is enough for the uptime figure.
    db.rpc("site_metric_series", { p_site_id: siteId, p_since: since, p_bucket_minutes: 1440 }),
    db.from("site_services").select("name,kind,state,health,uptime_seconds,restarts").eq("site_id", siteId).order("name"),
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

const COMMAND_COLUMNS = "id,site_id,incident_id,action,target,status,reason,requested_at,expires_at,decided_at,decided_via,decided_by";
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

export async function addPerson(input: { name: string; phone: string; role: Person["role"] }): Promise<Person> {
  return mapPerson(await apiFetch<PersonRow>("/people", { method: "POST", body: input }));
}

export async function removePerson(personId: string): Promise<void> {
  await apiFetch(`/people/${personId}`, { method: "DELETE" });
}

export async function setPersonRole(personId: string, role: Person["role"]): Promise<Person> {
  return mapPerson(await apiFetch<PersonRow>(`/people/${personId}`, { method: "PATCH", body: { role } }));
}

/** Ask for a code on WhatsApp. `demoCode` is only there when the server was started for development. */
export async function sendPhoneCode(personId: string): Promise<PhoneCodeSent> {
  const answer = await apiFetch<{ expires_in_minutes: number; demo_code?: string }>(`/people/${personId}/phone-code`, { method: "POST" });
  return { expiresInMinutes: answer.expires_in_minutes, ...(typeof answer.demo_code === "string" ? { demoCode: answer.demo_code } : {}) };
}

export async function confirmPhoneCode(personId: string, code: string): Promise<Person> {
  return mapPerson(await apiFetch<PersonRow>(`/people/${personId}/phone-confirm`, { method: "POST", body: { code } }));
}

// ---- WhatsApp

type WhatsappRow = {
  can_send: boolean;
  can_receive: boolean;
  business_number: string | null;
  chat_link: string | null;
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
