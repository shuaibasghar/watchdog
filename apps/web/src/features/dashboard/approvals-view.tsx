"use client";

import Link from "next/link";
import { useState } from "react";
import { Card, PageHeader, buttonClass, outlineButtonClass } from "@/components/ui/card";
import { Empty, LoadError, Loading } from "@/components/ui/query-state";
import { Badge } from "@/components/ui/status-badge";
import { useToast } from "@/components/ui/toast";
import { describeAction, formatDateTime, humanize, shortAgo, timeLeft } from "@/lib/format";
import { useNow } from "@/lib/use-now";
import { ALLOWED_ACTIONS } from "@/lib/allowed-actions";
import type { Command, CommandStatus } from "@/types/dashboard";
import { useAudit, useCommands, useDecideCommand } from "./hooks";

const STATUS: Record<CommandStatus, { label: string; tone: "green" | "red" | "amber" | "gray" }> = {
  pending_approval: { label: "Waiting", tone: "amber" },
  succeeded: { label: "Done", tone: "green" },
  failed: { label: "Failed", tone: "red" },
  rejected: { label: "Rejected", tone: "gray" },
  expired: { label: "Expired", tone: "gray" },
};

/** "Approved via WhatsApp", "Rejected via the dashboard", "Expired". */
export function decisionText(command: Command): string {
  if (command.status === "expired") return "Expired, nobody answered";
  if (command.status === "pending_approval") return "Waiting";
  const via = command.decidedVia === "whatsapp" ? "WhatsApp" : "the dashboard";
  return `${command.status === "rejected" ? "Rejected" : "Approved"} via ${via}`;
}

export function ApprovalsView() {
  const commands = useCommands();
  const audit = useAudit();
  const now = useNow(5000);

  const waiting = (commands.data ?? []).filter((c) => c.status === "pending_approval");
  const history = (commands.data ?? []).filter((c) => c.status !== "pending_approval");

  return (
    <>
      <PageHeader
        title="Approvals"
        subtitle="Nothing runs on your server until you approve it here or on WhatsApp."
      />

      {commands.isPending && <Loading />}
      {commands.isError && <LoadError onRetry={() => commands.refetch()} />}

      {commands.isSuccess && (
        <>
          <h2 className="mb-3 text-lg font-semibold">Waiting for you</h2>
          {waiting.length === 0 ? (
            <Empty>Nothing is waiting. You are all caught up.</Empty>
          ) : (
            <ul className="space-y-3">
              {waiting.map((command) => (
                <li key={command.id}>
                  <PendingCard command={command} />
                </li>
              ))}
            </ul>
          )}

          <h2 className="mt-10 mb-3 text-lg font-semibold">History</h2>
          {history.length === 0 ? (
            <Empty>No past requests.</Empty>
          ) : (
            <ul className="divide-y divide-foreground/10 rounded-2xl border border-foreground/15">
              {history.map((command) => (
                <li key={command.id} className="flex flex-wrap items-center justify-between gap-2 p-4 text-sm">
                  <div className="min-w-0">
                    <p className="font-medium">{describeAction(command.action, command.target)}</p>
                    <p className="text-xs opacity-60">
                      {command.siteName} · {shortAgo(command.requestedAt, now)} · {decisionText(command)}
                    </p>
                  </div>
                  <Badge tone={STATUS[command.status].tone}>{STATUS[command.status].label}</Badge>
                </li>
              ))}
            </ul>
          )}
        </>
      )}

      <h2 className="mt-10 mb-3 text-lg font-semibold">Audit log</h2>
      {audit.isPending && <Loading />}
      {audit.isError && <LoadError onRetry={() => audit.refetch()} />}
      {audit.isSuccess && (
        <ul className="divide-y divide-foreground/10 rounded-2xl border border-foreground/15">
          {audit.data.map((entry) => (
            <li key={entry.id} className="p-4 text-sm">
              <p>
                <span className="font-medium">{entry.event}</span> <span className="opacity-60">· {entry.actor}</span>
              </p>
              <p className="opacity-80">{entry.detail}</p>
              <p className="mt-0.5 text-xs opacity-50">{formatDateTime(entry.at)}</p>
            </li>
          ))}
        </ul>
      )}

      <p className="mt-8 text-xs opacity-60">
        WatchDog can only ask for these actions: {ALLOWED_ACTIONS.map(humanize).join(", ")}. Each one needs your approval
        and is turned off for a site until you enable it in <Link href="/settings" className="underline">Settings</Link>.
      </p>
    </>
  );
}

export function PendingCard({ command }: { command: Command }) {
  const now = useNow(1000);
  const toast = useToast();
  const decide = useDecideCommand();
  // Approving asks once more, so a mis-click cannot run an action on the server.
  const [confirming, setConfirming] = useState(false);

  function run(decision: "approve" | "reject") {
    decide.mutate(
      { id: command.id, decision },
      {
        onSuccess: () => toast.success(decision === "approve" ? "Approved. The action ran." : "Rejected. Nothing was run."),
        onError: (error) => {
          setConfirming(false);
          toast.error(error.message);
        },
      },
    );
  }

  return (
    <Card className="border-amber-500/50">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="font-semibold">{describeAction(command.action, command.target)}</p>
          <p className="text-xs opacity-60">
            {command.siteName} · asked {shortAgo(command.requestedAt, now)} ·{" "}
            <span className="font-medium">{timeLeft(command.expiresAt, now)}</span>
          </p>
        </div>
        <Badge tone="amber">Waiting</Badge>
      </div>

      <p className="mt-3 text-sm opacity-80">
        <span className="font-medium">Why: </span>
        {command.reason}
      </p>
      {command.incidentId && (
        <p className="mt-1 text-sm">
          <Link href={`/incidents/${command.incidentId}`} className="underline">
            See the incident
          </Link>
        </p>
      )}

      <div className="mt-4 flex flex-wrap items-center gap-2">
        {confirming ? (
          <>
            <span className="text-sm">
              Run <strong>{humanize(command.action).toLowerCase()}</strong> on <strong>{command.target}</strong> now?
            </span>
            <button type="button" disabled={decide.isPending} onClick={() => run("approve")} className={buttonClass}>
              {decide.isPending ? "Running..." : "Yes, run it"}
            </button>
            <button type="button" disabled={decide.isPending} onClick={() => setConfirming(false)} className={outlineButtonClass}>
              Cancel
            </button>
          </>
        ) : (
          <>
            <button type="button" disabled={decide.isPending} onClick={() => setConfirming(true)} className={buttonClass}>
              Approve
            </button>
            <button type="button" disabled={decide.isPending} onClick={() => run("reject")} className={outlineButtonClass}>
              Reject
            </button>
          </>
        )}
      </div>
    </Card>
  );
}
