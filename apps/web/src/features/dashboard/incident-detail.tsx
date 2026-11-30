"use client";

import Link from "next/link";
import { Card, PageHeader } from "@/components/ui/card";
import { LoadError, Loading } from "@/components/ui/query-state";
import { Badge } from "@/components/ui/status-badge";
import { formatDateTime, humanize } from "@/lib/format";
import { useCommands, useIncident, useIncidentTimeline } from "./hooks";
import { IncidentBadges } from "./incidents-list";
import { TraceList } from "./trace-list";

export function IncidentDetail({ id }: { id: string }) {
  const incident = useIncident(id);
  const commands = useCommands();
  const timeline = useIncidentTimeline(id);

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
      <PageHeader
        title={humanize(data.type)}
        subtitle={`${data.siteName} · started ${formatDateTime(data.openedAt)}`}
        action={
          <div className="flex gap-2">
            <IncidentBadges incident={data} />
          </div>
        }
      />

      <Card className="mb-6">
        <h2 className="mb-1 font-semibold">What happened</h2>
        <p className="text-sm opacity-80">{data.summary}</p>
        {data.resolvedAt && <p className="mt-2 text-xs opacity-60">Resolved {formatDateTime(data.resolvedAt)}</p>}
      </Card>

      <Card className="mb-6">
        <h2 className="mb-2 font-semibold">Diagnosis</h2>
        {data.diagnosis === null ? (
          <p className="text-sm">
            Not diagnosed yet. The rule engine opened this incident; the agent has not looked at it. The numbers behind it are in
            the steps below.
          </p>
        ) : data.diagnosis.likelyCause === null ? (
          <p className="text-sm">
            The agent is <strong>unsure</strong>. It looked at {data.diagnosis.evidenceCount} things and none of them
            pointed to one clear cause, so it did not guess and proposed no action.
          </p>
        ) : (
          <p className="text-sm">
            Likely cause: <strong>{data.diagnosis.likelyCause}</strong>{" "}
            <span className="opacity-60">(evidence: {data.diagnosis.evidenceCount} tool results)</span>
          </p>
        )}
        {data.diagnosis && (
        <p className="mt-2 flex items-center gap-2 text-sm">
          Confidence:{" "}
          <Badge tone={data.diagnosis.confidence === "high" ? "green" : data.diagnosis.confidence === "unsure" ? "gray" : "amber"}>
            {humanize(data.diagnosis.confidence)}
          </Badge>
        </p>
        )}
      </Card>

      {data.advice && data.advice.length > 0 && (
        <Card className="mb-6">
          <h2 className="mb-2 font-semibold">What you can do</h2>
          <ul className="list-disc space-y-1 pl-5 text-sm">
            {data.advice.map((tip) => (
              <li key={tip}>{tip}</li>
            ))}
          </ul>
          <p className="mt-2 text-xs opacity-60">WatchDog only advises here. It never blocks addresses or changes your firewall.</p>
        </Card>
      )}

      {timeline.data && timeline.data.length > 0 && (
        <Card className="mb-6">
          <h2 className="mb-1 font-semibold">Timeline</h2>
          <p className="mb-3 text-xs opacity-60">From the first sign to the end: what the agent looked at, what was asked, approved and run, and how it ended.</p>
          <ol className="space-y-3 border-l border-edge pl-4">
            {timeline.data.map((event) => (
              <li key={event.id} className="relative text-sm">
                <span
                  aria-hidden
                  className={`absolute -left-[1.4rem] top-1.5 size-2.5 rounded-full ${
                    event.kind === "resolved" || event.kind === "ran" ? "bg-neon-green" : event.kind === "failed" || event.kind === "opened" ? "bg-neon-red" : event.kind === "rejected" || event.kind === "expired" ? "bg-neon-amber" : "bg-cyan"
                  }`}
                />
                <p className="font-medium">{event.title}</p>
                <p className="text-xs opacity-60">{formatDateTime(event.at)}</p>
                {event.detail && <p className="mt-1 text-xs opacity-80">{event.detail}</p>}
              </li>
            ))}
          </ol>
        </Card>
      )}

      <h2 className="mb-1 text-lg font-semibold">What the agent did</h2>
      <p className="mb-3 text-xs opacity-60">Each step shows which tool ran and what it found.</p>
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
