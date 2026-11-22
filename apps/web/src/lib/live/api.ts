/**
 * The real backend for the dashboard's reads: sites, status, metrics and incidents come straight
 * from Supabase. Row level security limits every query to the user's own tenants, so no tenant
 * filter is written here.
 *
 * Anything without a real backend yet is either empty (approvals, audit log) or refuses with a
 * clear message (actions, scans). Each of those is replaced when its backend step is built.
 */
import { RANGE_SETTINGS } from "@/lib/ranges";
import { getSupabase } from "@/lib/supabase/client";
import type { ChatAnswer, Command, AuditEntry, Incident, MetricPoint, MetricRange, Site, SiteDetail } from "@/types/dashboard";
import {
  mapIncident,
  mapSeries,
  mapSite,
  mapSiteDetail,
  uptimePercent,
  type ErrorLogRow,
  type IncidentRow,
  type SeriesRow,
  type SiteRow,
  type StatusRow,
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

// ---- not connected yet

/** No approvals exist until the agent can ask for actions. */
export async function listCommands(): Promise<Command[]> {
  return [];
}

/** The audit log is written by the action and approval steps, which are not built yet. */
export async function listAudit(): Promise<AuditEntry[]> {
  return [];
}

export async function askAgent(): Promise<ChatAnswer> {
  return {
    answer: "The assistant is not connected yet. It will answer questions about your sites once the agent is built.",
    trace: [],
  };
}

const notConnected = (what: string) => async (): Promise<never> => {
  throw new Error(`${what} is not connected to the real backend yet.`);
};

export const decideCommand = notConnected("Approving");
export const requestAction = notConnected("Asking for an action");
export const setActionsEnabled = notConnected("Turning actions on or off");
export const setAllowedTargets = notConnected("Changing the allowed list");
export const addSite = notConnected("Adding a site from here");
export const verifySite = notConnected("Verifying a site from here");
export const rotateToken = notConnected("Rotating the token");
export const scanSite = notConnected("Scanning");
export const scanAll = notConnected("Scanning");
export const removeSite = notConnected("Removing a site");
