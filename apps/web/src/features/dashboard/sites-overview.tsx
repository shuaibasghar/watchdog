"use client";

import Link from "next/link";
import { Card, PageHeader, StatCard, buttonClass } from "@/components/ui/card";
import { Empty, LoadError, Loading } from "@/components/ui/query-state";
import { SiteStatusBadge } from "@/components/ui/status-badge";
import { formatPercent } from "@/lib/format";
import { useNow } from "@/lib/use-now";
import type { Site } from "@/types/dashboard";
import { ActivityFeed } from "./activity-feed";
import { PendingCard } from "./approvals-view";
import { FleetCharts } from "./fleet-charts";
import { useCommands, useSites } from "./hooks";
import { LiveIndicator } from "./live-indicator";
import { useRole } from "./role";
import { ScanButton } from "./scan-button";
import { CollectorLine, IncidentCallout, SiteFacts } from "./site-facts";

export function SitesOverview() {
  const sites = useSites();
  const list = sites.data ?? [];
  const now = useNow(1000);
  const { isOwner } = useRole();

  const count = (status: Site["status"]) => list.filter((s) => s.status === status).length;
  // While loading, a dash is shown instead of a misleading 0.
  const show = (value: number) => (sites.isSuccess ? value : "-");
  const needsAttention = count("down") + count("degraded") + count("unknown");

  return (
    <>
      <PageHeader
        title="Your sites"
        subtitle="Live status of every website you monitor."
        action={
          <div className="flex flex-wrap items-center gap-3">
            <LiveIndicator
              updatedAt={sites.dataUpdatedAt}
              failed={sites.isError}
              paused={sites.fetchStatus === "paused"}
            />
            {list.some((s) => s.ownership === "active") && <ScanButton />}
            {isOwner && (
              <Link href="/sites/new" className={buttonClass}>
                Add site
              </Link>
            )}
          </div>
        }
      />

      <div className="mb-6 grid grid-cols-2 gap-3 lg:grid-cols-5">
        <StatCard label="Up" value={show(count("up"))} hint={sites.isSuccess ? `of ${list.length} sites` : undefined} />
        <StatCard
          label="Down"
          value={<span className={count("down") > 0 ? "text-red-600 dark:text-red-400" : ""}>{show(count("down"))}</span>}
        />
        <StatCard label="Degraded" value={show(count("degraded"))} hint="slow" />
        <StatCard label="Unknown" value={show(count("unknown"))} hint="collector offline" />
        <StatCard label="Open incidents" value={show(list.reduce((sum, s) => sum + s.openIncidents, 0))} />
      </div>
      {sites.isError && !sites.data && <LoadError onRetry={() => sites.refetch()} />}

      <ApprovalsTile />

      <FleetCharts />

      <h2 className="mb-3 text-lg font-semibold">
        Sites
        {sites.isSuccess && needsAttention > 0 && (
          <span className="ml-2 text-sm font-normal opacity-60">{needsAttention} need attention</span>
        )}
      </h2>
      {sites.isPending && <Loading label="Loading your sites..." />}
      {sites.isSuccess && list.length === 0 && (
        <Empty>You have no sites yet. Add your first website and prove you own it with a DNS record.</Empty>
      )}
      <ul className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {list.map((site) => (
          <li key={site.id}>
            <SiteCard site={site} now={now} />
          </li>
        ))}
      </ul>

      <div className="mt-8">
        <ActivityFeed />
      </div>
    </>
  );
}

/** Requests waiting for the owner, answered right here without opening the approvals page. */
function ApprovalsTile() {
  const commands = useCommands();
  const waiting = (commands.data ?? []).filter((c) => c.status === "pending_approval");

  if (commands.isPending) return null;
  if (commands.isError) {
    return (
      <Card className="mb-6">
        <LoadError message="Could not load approval requests." onRetry={() => commands.refetch()} />
      </Card>
    );
  }
  if (waiting.length === 0) return null;

  return (
    <section className="mb-6" aria-label="Waiting for your approval">
      <h2 className="mb-3 text-lg font-semibold">
        Waiting for you <span className="text-sm font-normal opacity-60">({waiting.length})</span>
      </h2>
      <ul className="space-y-3">
        {waiting.map((command) => (
          <li key={command.id}>
            <PendingCard command={command} />
          </li>
        ))}
      </ul>
    </section>
  );
}

function SiteCard({ site, now }: { site: Site; now: number }) {
  const href = site.ownership === "pending" ? `/sites/new/${site.id}` : `/sites/${site.id}`;

  return (
    // The whole card opens the site (the title link stretches over it); the diagnosis link sits above it.
    <Card className="relative h-full hover:bg-foreground/5">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="truncate font-semibold">
            <Link href={href} className="after:absolute after:inset-0 after:rounded-2xl">
              {site.name}
            </Link>
          </h3>
          <p className="truncate text-xs opacity-60">{site.hostname}</p>
        </div>
        <SiteStatusBadge status={site.status} />
      </div>

      <IncidentCallout site={site} now={now} />

      {site.ownership === "suspended" && (
        <p className="mt-4 rounded-xl border border-red-500/40 bg-red-500/5 p-3 text-xs">
          Paused: the DNS record that proves ownership is gone. Open the site to prove it again.
        </p>
      )}

      {site.status === "unknown" && site.ownership !== "suspended" && (
        <p className="mt-4 rounded-xl border border-foreground/15 p-3 text-xs opacity-80">
          The collector went quiet, so WatchDog cannot see this site. It is not marked down.
        </p>
      )}

      {site.latest ? (
        <dl className="mt-4 grid grid-cols-4 gap-2 text-center text-sm">
          <Metric label="CPU" value={formatPercent(site.latest.cpu)} />
          <Metric label="RAM" value={formatPercent(site.latest.ram)} />
          <Metric label="Disk" value={formatPercent(site.latest.disk)} />
          <Metric label="Reply" value={site.latest.responseMs === null ? "-" : `${site.latest.responseMs} ms`} />
        </dl>
      ) : (
        <p className="mt-4 text-sm opacity-70">Verify the domain to start monitoring.</p>
      )}

      {site.ownership === "active" && (
        <div className="mt-4 space-y-1">
          <SiteFacts site={site} now={now} />
          <CollectorLine collector={site.collector} now={now} />
        </div>
      )}
    </Card>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs opacity-60">{label}</dt>
      <dd className="font-medium">{value}</dd>
    </div>
  );
}
