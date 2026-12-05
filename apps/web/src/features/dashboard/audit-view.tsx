"use client";

import { useState } from "react";
import { PageHeader } from "@/components/ui/card";
import { Empty, LoadError, Loading } from "@/components/ui/query-state";
import { Badge } from "@/components/ui/status-badge";
import { formatDateTime } from "@/lib/format";
import { useAudit } from "./hooks";

type Filter = "all" | "agent" | "owner" | "system";
const FILTERS: { value: Filter; label: string }[] = [
  { value: "all", label: "Everyone" },
  { value: "agent", label: "Agent" },
  { value: "owner", label: "Owners" },
  { value: "system", label: "System" },
];

/** Which group an actor belongs to, for the filter. */
function groupOf(actor: string): Exclude<Filter, "all"> {
  if (actor.startsWith("Agent")) return "agent";
  if (actor.startsWith("Owner")) return "owner";
  return "system";
}

const TONE = { agent: "amber", owner: "green", system: "gray" } as const;

/** Every recorded action: who did what, and when. Nothing here can be edited or deleted. */
export function AuditView() {
  const audit = useAudit();
  const [filter, setFilter] = useState<Filter>("all");
  const [search, setSearch] = useState("");

  const term = search.trim().toLowerCase();
  const shown = (audit.data ?? []).filter(
    (entry) =>
      (filter === "all" || groupOf(entry.actor) === filter) &&
      (!term || `${entry.event} ${entry.detail} ${entry.actor}`.toLowerCase().includes(term)),
  );

  return (
    <>
      <PageHeader title="Audit log" subtitle="A permanent record of what the agent, the owners and the system did." />

      <div className="mb-4 flex flex-wrap items-center gap-3">
        <div role="group" aria-label="Filter by who" className="inline-flex rounded-lg border border-foreground/25 p-0.5">
          {FILTERS.map((f) => (
            <button
              key={f.value}
              type="button"
              aria-pressed={filter === f.value}
              onClick={() => setFilter(f.value)}
              className={`rounded-md px-3 py-1 text-xs font-medium ${
                filter === f.value ? "bg-cyan/15 text-cyan shadow-[inset_0_0_0_1px_rgba(79,70,229,0.35)]" : "text-dim hover:bg-cyan/5"
              }`}
            >
              {f.label}
            </button>
          ))}
        </div>
        <label className="sr-only" htmlFor="audit-search">
          Search the log
        </label>
        <input
          id="audit-search"
          type="search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search the log..."
          className="min-w-0 flex-1 rounded-lg border border-slate-400 bg-white shadow-sm transition px-3 py-1.5 text-sm outline-none focus:border-indigo-500 focus:ring-4 focus:ring-indigo-100 sm:max-w-xs"
        />
      </div>

      {audit.isPending && <Loading />}
      {audit.isError && <LoadError onRetry={() => audit.refetch()} />}
      {audit.isSuccess && shown.length === 0 && <Empty>No entries match.</Empty>}
      {audit.isSuccess && shown.length > 0 && (
        <ul className="divide-y divide-foreground/10 rounded-2xl border border-foreground/15">
          {shown.map((entry) => (
            <li key={entry.id} className="p-4 text-sm">
              <p className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{entry.event}</span>
                <Badge tone={TONE[groupOf(entry.actor)]}>{entry.actor}</Badge>
              </p>
              <p className="mt-1 opacity-80">{entry.detail}</p>
              <p className="mt-0.5 text-xs opacity-50">{formatDateTime(entry.at)}</p>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
