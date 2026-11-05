"use client";

import Link from "next/link";
import { Card, PageHeader, StatCard, buttonClass } from "@/components/ui/card";
import { Empty, LoadError, Loading } from "@/components/ui/query-state";
import { SiteStatusBadge } from "@/components/ui/status-badge";
import { formatPercent, timeAgo } from "@/lib/format";
import type { Site } from "@/types/dashboard";
import { FleetCharts } from "./fleet-charts";
import { useIncidents, usePendingApprovals, useSites } from "./hooks";
import { ScanButton } from "./scan-button";

export function SitesOverview() {
  const sites = useSites();
  const pending = usePendingApprovals();
  const incidents = useIncidents();

  const list = sites.data ?? [];
  const up = list.filter((s) => s.status === "up").length;
  const down = list.filter((s) => s.status === "down").length;
  const openIncidents = list.reduce((sum, s) => sum + s.openIncidents, 0);

  return (
    <>
      <PageHeader
        title="Your sites"
        subtitle="Live status of every website you monitor."
        action={
          <div className="flex gap-2">
            {list.some((s) => s.ownership === "active") && <ScanButton />}
            <Link href="/sites/new" className={buttonClass}>
              Add site
            </Link>
          </div>
        }
      />

      <div className="mb-6 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatCard label="Sites up" value={up} hint={`of ${list.length} sites`} />
        <StatCard label="Sites down" value={<span className={down > 0 ? "text-red-600 dark:text-red-400" : ""}>{down}</span>} />
        <StatCard label="Open incidents" value={openIncidents} />
        <StatCard label="Waiting for you" value={pending} hint="approval requests" />
      </div>

      {sites.isSuccess && <FleetCharts sites={list} incidents={incidents.data ?? []} />}

      {sites.isPending && <Loading label="Loading your sites..." />}
      {sites.isError && <LoadError onRetry={() => sites.refetch()} />}
      {sites.isSuccess && list.length === 0 && (
        <Empty>You have no sites yet. Add your first website and prove you own it with a DNS record.</Empty>
      )}

      <ul className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {list.map((site) => (
          <li key={site.id}>
            <SiteCard site={site} />
          </li>
        ))}
      </ul>
    </>
  );
}

function SiteCard({ site }: { site: Site }) {
  return (
    <Link href={site.ownership === "pending" ? `/sites/new/${site.id}` : `/sites/${site.id}`} className="block rounded-2xl hover:bg-foreground/5">
      <Card className="h-full">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <h2 className="truncate font-semibold">{site.name}</h2>
            <p className="truncate text-xs opacity-60">{site.hostname}</p>
          </div>
          <SiteStatusBadge status={site.status} />
        </div>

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

        <p className="mt-4 text-xs opacity-60">
          Last seen {timeAgo(site.lastSeenAt)}
          {site.openIncidents > 0 && ` · ${site.openIncidents} open incident${site.openIncidents === 1 ? "" : "s"}`}
        </p>
      </Card>
    </Link>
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
