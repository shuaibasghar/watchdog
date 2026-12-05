import Link from "next/link";
import { Badge } from "@/components/ui/status-badge";
import { daysUntil, formatSpan, humanize, shortAgo } from "@/lib/format";
import type { Confidence, Site } from "@/types/dashboard";

/** A certificate or domain with fewer days than this left is shown as a warning. */
const EXPIRY_WARNING_DAYS = 14;

/** "Collector: online, 12s ago". When it is quiet, the site is Unknown, not Down. */
export function CollectorLine({ collector, now }: { collector: Site["collector"]; now: number }) {
  if (!collector.lastReportAt) {
    return <p className="text-[11.5px] text-dim">Collector: waiting for the first report</p>;
  }
  return (
    <p className={`text-[11.5px] ${collector.online ? "text-dim" : "font-medium text-neon-red"}`}>
      Collector:{" "}
      {collector.online
        ? `online, ${shortAgo(collector.lastReportAt, now)}`
        : `offline, last report ${shortAgo(collector.lastReportAt, now)}`}
    </p>
  );
}

function Expiry({ label, iso, now }: { label: string; iso: string | null; now: number }) {
  if (!iso) return <span className="text-dim">{label} -</span>;
  const days = daysUntil(iso, now);
  const warn = days < EXPIRY_WARNING_DAYS;
  const text = days < 0 ? "expired" : `${days} day${days === 1 ? "" : "s"}`;
  return (
    <span className={warn ? "font-medium text-neon-amber" : "text-dim"}>
      {label} {text}
      {warn && days >= 0 && <span aria-label="expires soon"> ⚠</span>}
    </span>
  );
}

/** Uptime over 24 hours, SSL and domain expiry on one line. */
export function SiteFacts({ site, now }: { site: Site; now: number }) {
  return (
    <p className="flex flex-wrap gap-x-4 gap-y-1 text-[11.5px]">
      <span className="text-dim">Uptime 24h {site.uptime24h === null ? "-" : `${site.uptime24h.toFixed(2)}%`}</span>
      <Expiry label="SSL" iso={site.sslExpiresAt} now={now} />
      <Expiry label="Domain" iso={site.domainExpiresAt} now={now} />
    </p>
  );
}

const CONFIDENCE_TONE: Record<Confidence, "green" | "amber" | "gray"> = {
  high: "green",
  medium: "amber",
  low: "amber",
  unsure: "gray",
};

/**
 * What the agent thinks is wrong with a Down or Degraded site. When it is unsure it says so,
 * because that honesty is the point of the product.
 */
export function IncidentCallout({ site, now }: { site: Site; now: number }) {
  const incident = site.incident;
  if (!incident) return null;

  const { diagnosis } = incident;
  const lead = site.status === "down" ? "Down for" : site.status === "degraded" ? "Slow for" : "Open for";
  const unsure = diagnosis !== null && diagnosis.likelyCause === null;

  return (
    <div
      className={`relative z-10 mt-4 rounded-xl border p-3 text-[13px] leading-snug ${
        incident.severity === "critical" ? "border-neon-red/30 bg-neon-red/10 text-neon-red" : "border-neon-amber/25 bg-neon-amber/10 text-neon-amber"
      }`}
    >
      <p className="flex flex-wrap items-center gap-2 font-medium">
        {lead} {formatSpan(now - Date.parse(incident.openedAt))}
        <Badge tone={incident.severity === "critical" ? "red" : "amber"}>{humanize(incident.severity)}</Badge>
      </p>
      {diagnosis === null ? (
        <>
          <p className="mt-1">{incident.title}</p>
          <p className="mt-1 text-xs text-dim">Not diagnosed yet: the agent has not looked at this problem.</p>
        </>
      ) : unsure ? (
        <p className="mt-1">
          The agent is <strong>unsure</strong> about the cause. It checked {diagnosis.evidenceCount} things and found no single
          explanation.
        </p>
      ) : (
        <p className="mt-1">
          Likely cause: {diagnosis.likelyCause}{" "}
          <span className="text-dim">(evidence: {diagnosis.evidenceCount} tool results)</span>
        </p>
      )}
      <p className="mt-2 flex flex-wrap items-center gap-2">
        {diagnosis && (
          <>
            <span className="text-xs">Confidence:</span>
            <Badge tone={CONFIDENCE_TONE[diagnosis.confidence]}>{humanize(diagnosis.confidence)}</Badge>
          </>
        )}
        <Link href={`/incidents/${incident.id}`} className="ml-auto text-xs font-medium text-cyan hover:underline">
          {diagnosis ? "View diagnosis" : "View details"}
        </Link>
      </p>
    </div>
  );
}
