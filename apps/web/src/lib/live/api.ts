/**
 * The real backend for the dashboard's reads: sites, status, metrics and incidents come straight
 * from Supabase. Row level security limits every query to the user's own tenants, so no tenant
 * filter is written here.
 *
 * Anything without a real backend yet is either empty (approvals, audit log) or refuses with a
 * clear message (actions, scans). Each of those is replaced when its backend step is built.
 */
import { ApiError, apiFetch } from "@/lib/api-client";
import { RANGE_SETTINGS } from "@/lib/ranges";
import { getSupabase } from "@/lib/supabase/client";
import type {
  AuditEntry,
  ChatAnswer,
  CollectorToken,
  Command,
  Incident,
  MetricPoint,
  MetricRange,
  Proxy,
  Runtime,
  Site,
  SiteDetail,
} from "@/types/dashboard";
import {
  mapAgentAnswer,
  mapIncident,
  mapSeries,
  mapSite,
  mapSiteDetail,
  tokenFromVerify,
  uptimePercent,
  type ErrorLogRow,
  type IncidentRow,
  type SeriesRow,
  type AskResponse,
  type SiteRow,
  type StatusRow,
  type VerifyAnswer,
} from "./mappers";

const SITE_COLUMNS = "id,name,url,hostname,status,settings";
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
  const [site, status, open, logs, challenge, series] = await Promise.all([
    db.from("sites").select(SITE_COLUMNS).eq("id", siteId).maybeSingle(),
    db.from("site_status").select(STATUS_COLUMNS).eq("site_id", siteId).maybeSingle(),
    db.from("incidents").select(INCIDENT_COLUMNS).eq("site_id", siteId).neq("status", "resolved"),
    db.from("error_logs").select("id,occurred_at,source,container_name,level,http_status,message").eq("site_id", siteId).order("occurred_at", { ascending: false }).limit(ERROR_LOG_LIMIT),
    db.from("domain_verifications").select("token").eq("site_id", siteId).is("verified_at", null).maybeSingle(),
    // One big bucket per day is enough for the uptime figure.
    db.rpc("site_metric_series", { p_site_id: siteId, p_since: since, p_bucket_minutes: 1440 }),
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

// ---- not connected yet

/** No approvals exist until the agent can ask for actions. */
export async function listCommands(): Promise<Command[]> {
  return [];
}

/** The audit log is written by the action and approval steps, which are not built yet. */
export async function listAudit(): Promise<AuditEntry[]> {
  return [];
}

// ---- the agent

/** Ask the agent about a site (the only active site when none is given). The key and the model stay on the server. */
export async function askAgent(question: string, siteId?: string): Promise<ChatAnswer> {
  const response = await apiFetch<AskResponse>("/agent/ask", {
    method: "POST",
    body: { question, ...(siteId ? { site_id: siteId } : {}) },
  });
  return mapAgentAnswer(response, new Date().toISOString());
}

const notConnected = (what: string) => async (): Promise<never> => {
  throw new Error(`${what} is not connected to the real backend yet.`);
};

export const decideCommand = notConnected("Approving");
export const requestAction = notConnected("Asking for an action");
export const setActionsEnabled = notConnected("Turning actions on or off");
export const setAllowedTargets = notConnected("Changing the allowed list");
export const rotateToken = notConnected("Rotating the token");
export const scanSite = notConnected("Scanning");
export const scanAll = notConnected("Scanning");
export const removeSite = notConnected("Removing a site");
