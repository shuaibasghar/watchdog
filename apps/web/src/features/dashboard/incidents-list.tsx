"use client";

import Link from "next/link";
import { useState } from "react";
import { PageHeader } from "@/components/ui/card";
import { Empty, LoadError, Loading } from "@/components/ui/query-state";
import { Badge } from "@/components/ui/status-badge";
import { humanize, timeAgo } from "@/lib/format";
import type { Incident } from "@/types/dashboard";
import { useIncidents } from "./hooks";

type Filter = "all" | "open" | "resolved";
const FILTERS: { value: Filter; label: string }[] = [
  { value: "all", label: "All" },
  { value: "open", label: "Open" },
  { value: "resolved", label: "Resolved" },
];

export function IncidentBadges({ incident }: { incident: Incident }) {
  return (
    <>
      <Badge tone={incident.status === "open" ? "red" : "green"}>{incident.status === "open" ? "Open" : "Resolved"}</Badge>
      <Badge tone={incident.severity === "critical" ? "red" : "amber"}>
        {incident.severity === "critical" ? "Critical" : "Warning"}
      </Badge>
    </>
  );
}

export function IncidentsList() {
  const incidents = useIncidents();
  const [filter, setFilter] = useState<Filter>("all");

  const shown = (incidents.data ?? []).filter((i) => filter === "all" || i.status === filter);

  return (
    <>
      <PageHeader title="Incidents" subtitle="Problems WatchDog found on your sites, and what was done about them." />

      <div role="group" aria-label="Filter" className="mb-4 inline-flex rounded-lg border border-foreground/25 p-0.5">
        {FILTERS.map((f) => (
          <button
            key={f.value}
            type="button"
            aria-pressed={filter === f.value}
            onClick={() => setFilter(f.value)}
            className={`rounded-md px-3 py-1 text-xs font-medium ${
              filter === f.value ? "bg-cyan/15 text-cyan shadow-[inset_0_0_0_1px_rgba(0,240,255,0.35)]" : "text-dim hover:bg-cyan/5"
            }`}
          >
            {f.label}
          </button>
        ))}
      </div>

      {incidents.isPending && <Loading />}
      {incidents.isError && <LoadError onRetry={() => incidents.refetch()} />}
      {incidents.isSuccess && shown.length === 0 && <Empty>No {filter === "all" ? "" : `${filter} `}incidents.</Empty>}

      <ul className="space-y-3">
        {shown.map((incident) => (
          <li key={incident.id}>
            <Link
              href={`/incidents/${incident.id}`}
              className="block rounded-2xl border border-foreground/15 p-4 hover:bg-foreground/5"
            >
              <div className="flex flex-wrap items-center gap-2">
                <IncidentBadges incident={incident} />
                <span className="font-medium">{humanize(incident.type)}</span>
                <span className="text-sm opacity-60">· {incident.siteName}</span>
              </div>
              <p className="mt-2 text-sm opacity-80">{incident.summary}</p>
              <p className="mt-1 text-xs opacity-60">
                Started {timeAgo(incident.openedAt)}
                {incident.resolvedAt && ` · resolved ${timeAgo(incident.resolvedAt)}`}
              </p>
            </Link>
          </li>
        ))}
      </ul>
    </>
  );
}
