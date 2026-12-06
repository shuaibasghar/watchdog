"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Card, PageHeader, StatCard } from "@/components/ui/card";
import { Empty, LoadError, Loading } from "@/components/ui/query-state";
import { Badge, SiteStatusBadge } from "@/components/ui/status-badge";
import { formatDateTime, formatPercent, formatUptime, humanize, shortAgo } from "@/lib/format";
import { useNow } from "@/lib/use-now";
import type { MetricRange, SiteDetail } from "@/types/dashboard";
import { ActionsCard } from "./actions-card";
import { useDeployProfile, useIncidents, useMetrics, useServerUpdates, useSite, useSiteLibraries, useStartReverify } from "./hooks";
import { LiveIndicator } from "./live-indicator";
import { MetricCharts } from "./metric-charts";
import { ScanButton } from "./scan-button";
import { CollectorLine, IncidentCallout, SiteFacts } from "./site-facts";
import { TraceList } from "./trace-list";

const RANGES: { value: MetricRange; label: string }[] = [
  { value: "1h", label: "1 hour" },
  { value: "6h", label: "6 hours" },
  { value: "24h", label: "24 hours" },
  { value: "7d", label: "7 days" },
];

export function SiteDetailView({ id }: { id: string }) {
  const router = useRouter();
  const site = useSite(id);
  const unverified = site.data?.ownership === "pending";

  // A site whose domain is not verified yet continues the add-site steps.
  useEffect(() => {
    if (unverified) router.replace(`/sites/new/${id}`);
  }, [unverified, id, router]);

  if (site.isPending) return <Loading label="Loading the site..." />;
  if (site.isError) return <LoadError message="This site could not be found." onRetry={() => site.refetch()} />;
  if (unverified) return <Loading label="Opening the verification steps..." />;
  return (
    <>
      {site.data.ownership === "suspended" && <SuspendedNotice site={site.data} />}
      <VerifiedSite site={site.data} />
    </>
  );
}

/** Shown while a site is suspended: what happened, what it means, and the way back. */
type LogGroup = { source: string; lines: SiteDetail["errorLogs"]; errors: number };

/** The log lines grouped by where they came from, the reported containers first and then the rest, each group newest first. */
function groupLogs(lines: SiteDetail["errorLogs"], order: string[]): LogGroup[] {
  const groups = new Map<string, LogGroup>();
  for (const line of [...lines].sort((a, b) => Date.parse(b.at) - Date.parse(a.at))) {
    const group = groups.get(line.source) ?? { source: line.source, lines: [], errors: 0 };
    group.lines.push(line);
    if (line.level === "error") group.errors += 1;
    groups.set(line.source, group);
  }
  const rank = (source: string) => {
    const at = order.indexOf(source);
    return at === -1 ? order.length : at;
  };
  return [...groups.values()].sort((a, b) => rank(a.source) - rank(b.source) || b.errors - a.errors);
}

function SuspendedNotice({ site }: { site: SiteDetail }) {
  const router = useRouter();
  const reverify = useStartReverify();
  const [error, setError] = useState<string | null>(null);

  function start() {
    setError(null);
    reverify.mutate(site.id, {
      onSuccess: () => router.push(`/sites/new/${site.id}`),
      onError: (e) => setError(e.message),
    });
  }

  return (
    <section role="alert" className="mb-4 rounded-2xl border border-red-500/40 bg-red-500/5 p-4 text-sm">
      <h2 className="font-semibold">Monitoring is paused for {site.hostname}</h2>
      <p className="mt-1">
        WatchDog could not find the DNS record that proves you own this domain, several checks in a row. Until you prove it again,
        this site&apos;s collector is refused (its old token no longer works), no alerts are sent for it and no action can run. What
        you see below is the last data received.
      </p>
      <p className="mt-1 opacity-80">If the record was removed by mistake, add it back. If you no longer own the domain, remove the site in Settings.</p>
      <div className="mt-3 flex flex-wrap items-center gap-3">
        <button type="button" onClick={start} disabled={reverify.isPending} className="rounded-lg border border-foreground/30 px-3 py-1.5 font-medium hover:bg-foreground/5 disabled:opacity-50">
          {reverify.isPending ? "Preparing..." : "Prove ownership again"}
        </button>
        {error && <span className="text-red-600">{error}</span>}
      </div>
    </section>
  );
}

function VerifiedSite({ site }: { site: SiteDetail }) {
  const [range, setRange] = useState<MetricRange>("6h");
  const metrics = useMetrics(site.id, range);
  const incidents = useIncidents();
  const updates = useServerUpdates(site.id);
  const libraries = useSiteLibraries(site.id);
  const profile = useDeployProfile(site.id);
  const now = useNow(1000);
  const latest = site.latest;
  const proxyName = site.proxy === "caddy" ? "Caddy" : site.proxy === "nginx" ? "Nginx" : null;

  const siteIncidents = (incidents.data ?? []).filter((i) => i.siteId === site.id);
  // The agent trace shown is for the open incident, or else the newest one.
  const focus = siteIncidents.find((i) => i.status === "open") ?? siteIncidents[0];

  const running = site.services.filter((s) => s.state === "running").length;
  const stopped = site.services.length - running;
  // The log lines of each container (and of the web server), newest first; the containers that were reported come first.
  const logGroups = groupLogs(site.errorLogs, site.services.map((s) => s.name));
  const errorCount = new Map(logGroups.map((g) => [g.source, g.lines.length]));

  return (
    <>
      <p className="mb-2 text-sm">
        <Link href="/" className="opacity-70 hover:underline">
          &larr; All sites
        </Link>
      </p>
      <PageHeader
        title={site.name}
        subtitle={`${site.hostname} · ${site.runtime === "docker" ? "Docker" : "PM2"}${proxyName ? ` behind ${proxyName}` : ""}`}
        action={
          <div className="flex items-center gap-3">
            <SiteStatusBadge status={site.status} />
            <ScanButton siteId={site.id} />
          </div>
        }
      />

      <div className="-mt-3 mb-4 space-y-1">
        <SiteFacts site={site} now={now} />
        <CollectorLine collector={site.collector} now={now} />
      </div>

      {site.status === "unknown" && (
        <p role="status" className="mb-4 rounded-xl border border-amber-500/40 bg-amber-500/5 p-3 text-sm">
          The collector stopped reporting {shortAgo(site.collector.lastReportAt, now)}, so WatchDog cannot see this site. It is
          <strong> not</strong> marked down. Check that the collector is still running on the server.
        </p>
      )}
      <div className="mb-6 -mt-4">
        <IncidentCallout site={site} now={now} />
      </div>

      <div className="mb-6 grid grid-cols-2 gap-3 lg:grid-cols-5">
        <StatCard label="Last seen" value={<span className="text-lg">{shortAgo(site.lastSeenAt, now)}</span>} />
        <StatCard
          label="CPU"
          value={formatPercent(latest?.cpu)}
          hint={`steal ${formatPercent(latest?.cpuSteal)} · wait ${formatPercent(latest?.cpuIowait)}`}
        />
        <StatCard label="Memory" value={formatPercent(latest?.ram)} />
        <StatCard label="Disk" value={formatPercent(latest?.disk)} />
        <StatCard
          label="Reply"
          value={latest?.responseMs == null ? "No answer" : `${latest.responseMs} ms`}
          hint={latest?.httpStatus ? `HTTP ${latest.httpStatus}` : undefined}
        />
      </div>

      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2 className="flex flex-wrap items-center gap-3 text-lg font-semibold">
          Metrics
          <span className="text-sm font-normal">
            <LiveIndicator updatedAt={metrics.dataUpdatedAt} failed={metrics.isError} paused={metrics.fetchStatus === "paused"} />
          </span>
        </h2>
        <div role="group" aria-label="Time range" className="flex rounded-lg border border-foreground/25 p-0.5">
          {RANGES.map((r) => (
            <button
              key={r.value}
              type="button"
              aria-pressed={range === r.value}
              onClick={() => setRange(r.value)}
              className={`rounded-md px-3 py-1 text-xs font-medium ${
                range === r.value ? "bg-cyan/15 text-cyan shadow-[inset_0_0_0_1px_rgba(79,70,229,0.35)]" : "text-dim hover:bg-cyan/5"
              }`}
            >
              {r.label}
            </button>
          ))}
        </div>
      </div>
      {metrics.isPending && <Loading label="Loading charts..." />}
      {metrics.isError && <LoadError onRetry={() => metrics.refetch()} />}
      {metrics.data && metrics.data.length > 0 && <MetricCharts points={metrics.data} range={range} incidents={siteIncidents} />}
      {metrics.data && metrics.data.length === 0 && <Empty>No data yet. Start the collector on your server.</Empty>}

      <div className="mt-8 grid gap-4 lg:grid-cols-[1fr_20rem]">
        <div className="space-y-4">
          <Card>
            <h2 className="mb-3 font-semibold">Incident timeline</h2>
            {incidents.isPending && <Loading />}
            {incidents.isError && <LoadError onRetry={() => incidents.refetch()} />}
            {incidents.isSuccess && siteIncidents.length === 0 && <p className="text-sm opacity-70">No incidents for this site.</p>}
            {/* Grows with its content up to max-h, then scrolls inside, so a long history never pushes the trace and logs far down. */}
            <ul className="max-h-[28rem] space-y-3 overflow-y-auto pr-2">
              {siteIncidents.map((incident) => (
                <li key={incident.id} className="text-sm">
                  <Link href={`/incidents/${incident.id}`} className="font-medium underline">
                    {humanize(incident.type)}
                  </Link>{" "}
                  <Badge tone={incident.status === "open" ? "red" : "green"}>{incident.status === "open" ? "Open" : "Resolved"}</Badge>
                  <p className="text-xs opacity-60">
                    {formatDateTime(incident.openedAt)}
                    {incident.resolvedAt && ` to ${formatDateTime(incident.resolvedAt)}`}
                  </p>
                  <p className="opacity-80">{incident.summary}</p>
                </li>
              ))}
            </ul>
          </Card>

          {focus && (
            <Card>
              <h2 className="mb-1 font-semibold">Agent trace</h2>
              <p className="mb-3 text-xs opacity-60">
                Which tools ran and what they found, for {humanize(focus.type).toLowerCase()} ({focus.status}).
              </p>
              <TraceList steps={focus.steps} />
            </Card>
          )}

        <Card>
          <h2 className="mb-1 font-semibold">Logs by container</h2>
          <p className="mb-3 text-xs opacity-60">
            The error and warning lines of each container and of the web server, newest first. Passwords, tokens and keys are hidden before logs are stored.
          </p>
          {logGroups.length === 0 ? (
            <p className="text-sm opacity-70">No errors in the logs.</p>
          ) : (
            <div className="space-y-2">
              {logGroups.map((group) => (
                <details key={group.source} open={group.lines.length > 0 && logGroups.length <= 3} className="rounded-xl border border-edge px-3 py-2">
                  <summary className="flex cursor-pointer flex-wrap items-center gap-2 text-sm font-medium">
                    {group.source}
                    <Badge tone={group.errors > 0 ? "red" : "amber"}>
                      {group.lines.length} line{group.lines.length === 1 ? "" : "s"}
                    </Badge>
                    {group.errors > 0 && group.errors !== group.lines.length && <span className="text-xs font-normal text-dim">{group.errors} error{group.errors === 1 ? "" : "s"}</span>}
                  </summary>
                  <ul className="mt-3 space-y-3">
                    {group.lines.map((log) => (
                      <li key={`${log.at}-${log.message.slice(0, 40)}`} className="text-sm">
                        <p className="flex items-center gap-2 text-xs opacity-60">
                          <Badge tone={log.level === "error" ? "red" : "amber"}>{log.level === "error" ? "Error" : "Warning"}</Badge>
                          {formatDateTime(log.at)}
                        </p>
                        <p className="mt-1 font-mono text-xs break-words">{log.message}</p>
                      </li>
                    ))}
                  </ul>
                </details>
              ))}
            </div>
          )}
        </Card>
        </div>

        <div className="space-y-4">
          <ActionsCard site={site} />

          <Card>
            <h2 className="mb-1 font-semibold">What WatchDog can run</h2>
            {profile.isPending ? (
              <p className="text-sm opacity-70">Checking...</p>
            ) : !profile.data ? (
              <p className="text-sm opacity-70">
                Nothing learned yet. Run the install command again on the server with <code className="font-mono">WD_RUNBOOKS=1</code>: it reads how your app is deployed once and writes the runbooks below.
              </p>
            ) : (
              <>
                {profile.data.projects.map((p) => (
                  <p key={p.name} className="text-xs opacity-70">
                    {p.name} · {p.services.length} service{p.services.length === 1 ? "" : "s"}
                    {p.git ? ` · git ${p.git.branch || "detached"} ${p.git.commit}${p.git.dirty ? " (has uncommitted changes)" : ""}` : " · not a git repository (no rollback)"}
                  </p>
                ))}
                <ul className="mt-3 space-y-3">
                  {profile.data.runbooks.map((rb) => (
                    <li key={rb.target} className="text-xs">
                      <p className="flex flex-wrap items-center gap-2">
                        <span className="font-mono font-medium">{rb.target}</span>
                        <Badge tone={rb.kind === "app" ? "amber" : "gray"}>{rb.kind === "app" ? "whole app" : "one service"}</Badge>
                      </p>
                      {rb.actions.map((action) => (
                        <p key={action} className="mt-1 opacity-80">
                          <strong>{action}</strong>: {(rb.commands[action] ?? []).join("; ")}
                        </p>
                      ))}
                    </li>
                  ))}
                </ul>
                <p className="mt-3 text-xs opacity-60">
                  Learned {shortAgo(profile.data.learnedAt, now)}. They run only after you approve a request (here, on WhatsApp or in the chat), as the owner of the project folder, and need
                  &quot;Allow redeploy and rollback&quot; in Settings. Ask the chat: &quot;redeploy the whole app&quot; or &quot;rollback&quot;.
                </p>
              </>
            )}
          </Card>

          <Card>
            <h2 className="mb-1 font-semibold">Website libraries</h2>
            {libraries.isPending ? (
              <p className="text-sm opacity-70">Checking...</p>
            ) : !libraries.data ? (
              <p className="text-sm opacity-70">
                No library list yet. The collector reads the lock files (package-lock.json, requirements.txt, composer.lock...) next to your website&apos;s code, found through Docker Compose, if it can read them.
              </p>
            ) : (
              <>
                <p className="text-sm">
                  <Badge tone={!libraries.data.checkedAt ? "gray" : libraries.data.problems.length === 0 ? "green" : libraries.data.problems.some((p) => p.severity === "CRITICAL" || p.severity === "HIGH") ? "red" : "amber"}>
                    {!libraries.data.checkedAt ? "Waiting to be checked" : libraries.data.problems.length === 0 ? "No known problems" : `${libraries.data.problems.length} known problem${libraries.data.problems.length === 1 ? "" : "s"}`}
                  </Badge>
                </p>
                <p className="mt-2 text-xs opacity-70">
                  {libraries.data.count} libraries{libraries.data.truncated ? " (list cut)" : ""} in {libraries.data.projects.join(", ") || "your project"}
                </p>
                {libraries.data.problems.length > 0 && (
                  <ul className="mt-3 space-y-2">
                    {libraries.data.problems.slice(0, 6).map((p) => (
                      <li key={`${p.id}-${p.package}`} className="text-xs">
                        <p className="flex flex-wrap items-center gap-2">
                          <span className="font-mono font-medium">{p.package} {p.version}</span>
                          <Badge tone={p.severity === "CRITICAL" || p.severity === "HIGH" ? "red" : p.severity === "MEDIUM" ? "amber" : "gray"}>{p.severity.toLowerCase()}</Badge>
                        </p>
                        <p className="opacity-70">{p.summary ?? p.id}{p.fixedIn ? ` · update to ${p.fixedIn} or newer` : ""}</p>
                      </li>
                    ))}
                  </ul>
                )}
                <p className="mt-2 text-xs opacity-60">
                  {libraries.data.checkedAt ? `Checked ${shortAgo(libraries.data.checkedAt, now)} against the public OSV database. ` : ""}WatchDog only reports this; it never changes your code.
                </p>
              </>
            )}
          </Card>

          <Card>
            <h2 className="mb-1 font-semibold">Server updates</h2>
            {updates.isPending ? (
              <p className="text-sm opacity-70">Checking...</p>
            ) : !updates.data ? (
              <p className="text-sm opacity-70">No report yet. The collector looks every few hours (Debian and Ubuntu servers).</p>
            ) : (
              <>
                <p className="text-sm">
                  <Badge tone={updates.data.security > 0 ? (updates.data.security >= 10 ? "red" : "amber") : "green"}>
                    {updates.data.security > 0 ? `${updates.data.security} security update${updates.data.security === 1 ? "" : "s"} waiting` : "No security updates waiting"}
                  </Badge>
                </p>
                <p className="mt-2 text-xs opacity-70">
                  {updates.data.upgradable} package{updates.data.upgradable === 1 ? "" : "s"} can be updated
                  {updates.data.restartNeeded ? " · the server needs a restart" : ""}
                  {updates.data.os ? ` · ${updates.data.os}` : ""}
                </p>
                {updates.data.packages.length > 0 && <p className="mt-1 break-words font-mono text-[11px] text-dim">{updates.data.packages.join(", ")}</p>}
                <p className="mt-2 text-xs opacity-60">Checked {shortAgo(updates.data.reportedAt, now)}. WatchDog only reports this; it never installs updates.</p>
              </>
            )}
          </Card>

          <Card>
            <h2 className="font-semibold">{site.runtime === "docker" ? "Containers" : "PM2 processes"}</h2>
            {site.services.length > 0 && (
              <p className="mb-3 text-xs opacity-60">
                {site.services.length} in all · {running} running
                {stopped > 0 ? ` · ${stopped} not running` : ""}
              </p>
            )}
            {site.services.length === 0 ? (
              <p className="mt-3 text-sm opacity-70">Nothing reported yet.</p>
            ) : (
              <ul className="divide-y divide-foreground/10">
                {site.services.map((s) => (
                  <li key={s.name} className="flex items-center justify-between gap-3 py-2 text-sm">
                    <div className="min-w-0">
                      <p className="truncate font-medium">{s.name}</p>
                      {s.image && <p className="truncate font-mono text-[11px] text-dim">{s.image}</p>}
                      <p className="text-xs opacity-60">
                        {s.state === "running" ? `Up ${formatUptime(s.uptimeSeconds)}` : "Not running"} ·{" "}
                        {/* Docker counts only the restarts its restart policy made after a crash; a restart by hand or by WatchDog
                            does not add to it (it shows as a fresh "Up" time instead). PM2 counts every restart. */}
                        <span title={s.kind === "container" ? "Restarts Docker made by itself after a crash. A restart by hand or by WatchDog is not counted: it shows as a new 'Up' time." : "Every restart PM2 made, by itself or by hand."}>
                          {s.restarts} {s.kind === "container" ? "crash " : ""}restart{s.restarts === 1 ? "" : "s"}
                        </span>
                        {s.health ? ` · health ${s.health}` : ""}
                        {errorCount.get(s.name) ? ` · ${errorCount.get(s.name)} log line${errorCount.get(s.name) === 1 ? "" : "s"}` : ""}
                      </p>
                    </div>
                    <Badge tone={s.state === "running" ? "green" : s.state === "restarting" ? "amber" : "red"}>
                      {s.state === "running" ? "Running" : s.state === "restarting" ? "Restarting" : "Stopped"}
                    </Badge>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      </div>
    </>
  );
}
