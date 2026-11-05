"use client";

import Link from "next/link";
import { Card, PageHeader } from "@/components/ui/card";
import { LoadError, Loading } from "@/components/ui/query-state";
import { formatDateTime, humanize } from "@/lib/format";
import { useCommands, useIncident } from "./hooks";
import { IncidentBadges } from "./incidents-list";
import { TraceList } from "./trace-list";

export function IncidentDetail({ id }: { id: string }) {
  const incident = useIncident(id);
  const commands = useCommands();

  if (incident.isPending) return <Loading />;
  if (incident.isError) return <LoadError message="This incident could not be found." onRetry={() => incident.refetch()} />;

  const data = incident.data;
  const related = (commands.data ?? []).filter((c) => c.incidentId === data.id);

  return (
    <div className="max-w-3xl">
      <p className="mb-2 text-sm">
        <Link href="/incidents" className="opacity-70 hover:underline">
          &larr; All incidents
        </Link>
      </p>
      <PageHeader title={humanize(data.type)} subtitle={`${data.siteName} · started ${formatDateTime(data.openedAt)}`} action={<div className="flex gap-2"><IncidentBadges incident={data} /></div>} />

      <Card className="mb-6">
        <h2 className="mb-1 font-semibold">What happened</h2>
        <p className="text-sm opacity-80">{data.summary}</p>
        {data.resolvedAt && <p className="mt-2 text-xs opacity-60">Resolved {formatDateTime(data.resolvedAt)}</p>}
      </Card>

      <h2 className="mb-3 text-lg font-semibold">What the agent did</h2>
      <TraceList steps={data.steps} />

      {related.length > 0 && (
        <Card className="mt-8">
          <h2 className="mb-2 font-semibold">Requested actions</h2>
          <ul className="space-y-1 text-sm">
            {related.map((c) => (
              <li key={c.id}>
                {humanize(c.action)} <span className="font-mono text-xs">{c.target}</span> ·{" "}
                {c.status === "pending_approval" ? (
                  <Link href="/approvals" className="underline">
                    waiting for your approval
                  </Link>
                ) : (
                  humanize(c.status)
                )}
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}
