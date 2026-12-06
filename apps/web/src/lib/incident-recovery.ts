import type { IncidentRecovery } from "@/types/dashboard";

/** One saved reading of the server (the metrics table), only what the explanation needs. */
export type RecoverySample = {
  at: string;
  cpu: number | null;
  ram: number | null;
  disk: number | null;
  responseMs: number | null;
  up: boolean | null;
};

/** An approved action that ran for the incident. */
export type RanAction = { action: string; target: string; finishedAt: string | null; message: string | null };

/** How many readings on each side of the end are averaged. */
const SIDE = 5;

type Measure = { label: string; read: (s: RecoverySample) => number | null; unit: "%" | " ms"; limitKey: string; defaultLimit: number };

const MEASURES: Partial<Record<string, Measure>> = {
  high_cpu: { label: "CPU", read: (s) => s.cpu, unit: "%", limitKey: "limit_percent", defaultLimit: 90 },
  high_memory: { label: "Memory", read: (s) => s.ram, unit: "%", limitKey: "limit_percent", defaultLimit: 90 },
  disk_pressure: { label: "Disk", read: (s) => s.disk, unit: "%", limitKey: "limit_percent", defaultLimit: 90 },
  slow_response: { label: "Response time", read: (s) => s.responseMs, unit: " ms", limitKey: "limit_ms", defaultLimit: 2000 },
};

const average = (values: number[]) => (values.length ? values.reduce((a, b) => a + b, 0) / values.length : null);
const show = (value: number | null, unit: string) => (value === null ? null : `${unit === "%" ? value.toFixed(1) : Math.round(value)}${unit}`);

/**
 * Why an incident ended, from what was saved and nothing else: an approved action that ran, else the readings just before and just
 * after the end (CPU, memory, disk, response time, the site answering), else the collector reporting again. Null while it is open.
 */
export function explainRecovery(
  incident: { type: string; evidence: unknown; resolvedAt: string | null },
  samples: RecoverySample[],
  ran: RanAction[],
): IncidentRecovery | null {
  if (!incident.resolvedAt) return null;
  const end = Date.parse(incident.resolvedAt);
  const sorted = [...samples].sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
  const before = sorted.filter((s) => Date.parse(s.at) <= end).slice(-SIDE);
  const after = sorted.filter((s) => Date.parse(s.at) > end).slice(0, SIDE);
  const readings: IncidentRecovery["readings"] = [];

  const measure = MEASURES[incident.type];
  if (measure) {
    const evidence = incident.evidence && typeof incident.evidence === "object" ? (incident.evidence as Record<string, unknown>) : {};
    const limit = typeof evidence[measure.limitKey] === "number" ? (evidence[measure.limitKey] as number) : measure.defaultLimit;
    const pick = (list: RecoverySample[]) => average(list.map(measure.read).filter((v): v is number => typeof v === "number"));
    readings.push({ label: measure.label, before: show(pick(before), measure.unit), after: show(pick(after), measure.unit), limit: show(limit, measure.unit) });
  }
  if (incident.type === "site_down" || incident.type === "error_spike") {
    const upShare = (list: RecoverySample[]) => {
      const known = list.filter((s) => s.up !== null);
      return known.length ? `${known.filter((s) => s.up).length} of ${known.length} checks answered` : null;
    };
    readings.push({ label: "Site answering", before: upShare(before), after: upShare(after), limit: null });
  }

  if (ran.length > 0) {
    const list = ran.map((r) => `${r.action.replace(/_/g, " ")} on ${r.target}`).join(", ");
    const said = ran.find((r) => r.message)?.message;
    return { how: "action", summary: `It was fixed by the action you approved: ${list}.${said ? ` The collector said: ${said}` : ""}`, readings };
  }
  if (incident.type === "collector_offline") {
    return { how: "recovered", summary: "The collector on the server started reporting again, so WatchDog closed it.", readings };
  }
  if (incident.type === "ssl_expiry") {
    return { how: "recovered", summary: "The certificate was renewed (the days left went back above the warning limit). WatchDog ran nothing.", readings };
  }
  const row = readings[0];
  if (row && row.after !== null) {
    const what = measure ? `${measure.label} went back under the limit (${row.limit}): about ${row.before ?? "?"} before the end, ${row.after} after.` : `${row.label}: ${row.after} after the end.`;
    return { how: "recovered", summary: `It cleared by itself: ${what} WatchDog ran nothing; the rule saw normal readings again and closed it.`, readings };
  }
  return {
    how: "unknown",
    summary: "WatchDog ran nothing. The rule saw normal readings again and closed it, but the readings around the end were not kept (old readings are removed after a while).",
    readings,
  };
}
