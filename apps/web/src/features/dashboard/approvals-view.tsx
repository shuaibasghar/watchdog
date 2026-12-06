"use client";

import Link from "next/link";
import { useState } from "react";
import { Card, PageHeader, buttonClass, outlineButtonClass } from "@/components/ui/card";
import { Empty, LoadError, Loading } from "@/components/ui/query-state";
import { Badge } from "@/components/ui/status-badge";
import { useToast } from "@/components/ui/toast";
import { describeAction, humanize, shortAgo, timeLeft } from "@/lib/format";
import { useNow } from "@/lib/use-now";
import { ALLOWED_ACTIONS } from "@/lib/allowed-actions";
import type { Command, CommandStatus } from "@/types/dashboard";
import { useCommands, useDecideCommand } from "./hooks";

const STATUS: Record<CommandStatus, { label: string; tone: "green" | "red" | "amber" | "gray" }> = {
  pending_approval: { label: "Waiting", tone: "amber" },
  approved: { label: "Approved", tone: "amber" },
  running: { label: "Running", tone: "amber" },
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
  const decision = `${command.status === "rejected" ? "Rejected" : "Approved"} via ${via}`;
  if (command.status === "approved") return `${decision}, waiting for the collector`;
  if (command.status === "running") return `${decision}, running now`;
  return decision;
}

export function ApprovalsView() {
  const commands = useCommands();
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

      <p className="mt-8 text-sm">
        <Link href="/audit" className="underline">
          See the full audit log
        </Link>
      </p>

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
  // The list refreshes every few seconds, so a request can run out of time while it is on screen.
  const expired = Date.parse(command.expiresAt) <= now;

  function run(decision: "approve" | "reject") {
    decide.mutate(
      { id: command.id, decision },
      {
        onSuccess: () => toast.success(decision === "approve" ? "Approved. The collector runs it next, and a box here shows the result." : "Rejected. Nothing was run.", { title: decision === "approve" ? "Approved" : "Rejected" }),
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
      {command.detail && (
        <pre className="mt-2 max-h-72 overflow-auto rounded-lg bg-foreground/5 p-2 font-mono text-xs whitespace-pre-wrap wrap-break-word">{command.detail}</pre>
      )}
      {command.incidentId && (
        <p className="mt-1 text-sm">
          <Link href={`/incidents/${command.incidentId}`} className="underline">
            See the incident
          </Link>
        </p>
      )}

      <div className="mt-4 flex flex-wrap items-center gap-2">
        {expired ? (
          <p className="text-sm opacity-70">This request expired. Nothing was run. Ask again if it is still needed.</p>
        ) : confirming ? (
          <>
            <span className="text-sm">
              Run <strong>{humanize(command.action).toLowerCase()}</strong> on <strong>{command.target}</strong> now?
              {(command.action === "redeploy" || command.action === "rollback") && (
                <span className="block text-xs opacity-70">
                  This runs the deploy command you wrote on your server and can change what your site serves. It may take several minutes.
                </span>
              )}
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
