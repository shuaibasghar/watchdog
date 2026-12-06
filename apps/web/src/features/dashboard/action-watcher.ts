"use client";

import { useEffect, useRef } from "react";
import { useToast, type Spot } from "@/components/ui/toast";
import { describeAction } from "@/lib/format";
import type { Command } from "@/types/dashboard";
import { useCommands } from "./hooks";

/**
 * Watches the actions (requests to restart, run a command, change a file...) and announces each change in the action spotlight:
 * a new request waiting for approval, approved, running, finished, failed, rejected or expired. What is already there when the
 * page opens is not announced (only what changes while you watch). A decision made in this dashboard is not announced twice:
 * the button that made it already said so.
 */
export function useActionWatcher() {
  const commands = useCommands();
  const toast = useToast();
  const seen = useRef<Map<string, Command["status"]> | null>(null);

  useEffect(() => {
    if (!commands.data) return;
    const before = seen.current;
    seen.current = new Map(commands.data.map((c) => [c.id, c.status]));
    if (!before) return; // the first list: remember it, announce nothing
    // Oldest first, so the queue reads in the order things happened.
    for (const command of [...commands.data].reverse()) {
      const was = before.get(command.id);
      if (was === command.status) continue;
      const spot = spotFor(command, was === undefined);
      // The same action keeps one box: "Running" turns into "Action finished" or "Action failed" in place.
      if (spot) toast.show({ ...spot, trackId: command.id });
    }
  }, [commands.data, toast]);
}

function spotFor(command: Command, isNew: boolean): Spot | null {
  const what = describeAction(command.action, command.target);
  const meta = `${command.siteName} · ${new Date(command.decidedAt ?? command.requestedAt).toLocaleTimeString()}`;
  const fromHere = command.decidedVia === "dashboard";
  const review = { label: "Review it now", href: "/approvals", primary: true };
  const later = { label: "Later", primary: false };
  const log = { label: "See the audit log", href: "/audit", primary: false };

  switch (command.status) {
    case "pending_approval":
      if (!isNew) return null;
      return {
        tone: "attention",
        title: "Approval needed",
        message: `WatchDog asks to ${what}. Nothing runs until you approve it.`,
        detail: command.detail ?? null,
        meta: command.reason ? `${meta} · ${command.reason}` : meta,
        actions: [later, review],
      };
    case "approved":
      if (fromHere) return null;
      return { tone: "info", busy: true, title: "Approved", message: `${capital(what)} was approved${command.decidedVia === "whatsapp" ? " on WhatsApp" : ""}. Waiting for the collector to start it.`, meta, actions: [{ label: "Hide", primary: true }] };
    case "running":
      return { tone: "info", busy: true, title: "Running now", message: `The collector is running: ${what}. This box shows the result when it ends.`, detail: command.detail ?? null, meta, actions: [{ label: "Hide", primary: true }] };
    case "succeeded":
      return { tone: "success", title: "Action finished", message: `${capital(what)} worked.`, meta, actions: [log, { label: "Great", primary: true }] };
    case "failed":
      return { tone: "error", title: "Action failed", message: `${capital(what)} did not work. The audit log has the reason.`, detail: command.detail ?? null, meta, actions: [{ label: "Close", primary: false }, { label: "See why", href: "/audit", primary: true }] };
    case "rejected":
      if (fromHere) return null;
      return { tone: "info", title: "Rejected", message: `${capital(what)} was rejected. Nothing was run.`, meta };
    case "expired":
      return { tone: "info", title: "Request expired", message: `Nobody approved ${what} in time, so it was not run.`, meta };
    default:
      return null;
  }
}

const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);
