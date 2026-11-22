"use client";

import Link from "next/link";
import { useState } from "react";
import { Card, outlineButtonClass } from "@/components/ui/card";
import { useToast } from "@/components/ui/toast";
import { isLive } from "@/lib/data-source";
import { describeAction } from "@/lib/format";
import type { CommandAction, SiteDetail } from "@/types/dashboard";
import { useRequestAction } from "./hooks";
import { useRole } from "./role";

/**
 * Restart, redeploy and rollback. These buttons never run anything: each one creates an approval
 * request, and the action runs only after an owner approves it.
 */
export function ActionsCard({ site }: { site: SiteDetail }) {
  const toast = useToast();
  const request = useRequestAction();
  const { isOwner } = useRole();
  const targets = site.allowedTargets;
  const [chosen, setChosen] = useState<string>("");
  // The select falls back to the first allowed target until the user picks one.
  const target = targets.includes(chosen) ? chosen : (targets[0] ?? "");

  const restart: CommandAction = site.runtime === "docker" ? "restart_container" : "restart_pm2_process";
  const buttons: { action: CommandAction; label: string }[] = [
    { action: restart, label: "Restart" },
    { action: "redeploy", label: "Redeploy" },
    { action: "rollback", label: "Roll back" },
  ];

  function ask(action: CommandAction) {
    request.mutate(
      { siteId: site.id, action, target },
      {
        onSuccess: () => toast.success(`Request created: ${describeAction(action, target)}. Approve it to run it.`),
        onError: (error) => toast.error(error.message),
      },
    );
  }

  const disabledReason = isLive
    ? "Actions are not connected to the real backend yet."
    : !isOwner
    ? "Only owners can ask for actions."
    : !site.actionsEnabled
    ? "Actions are off for this site."
    : targets.length === 0
      ? "No container or process is on the allowed list."
      : null;

  return (
    <Card>
      <h2 className="mb-1 font-semibold">Actions</h2>
      <p className="mb-3 text-xs opacity-60">
        These only ask for approval. Nothing runs until an owner approves it.
      </p>

      {disabledReason ? (
        <p className="text-sm">
          {disabledReason}{" "}
          <Link href="/settings" className="underline">
            Change in Settings
          </Link>
        </p>
      ) : (
        <div className="space-y-3">
          <div className="space-y-1">
            <label htmlFor={`target-${site.id}`} className="text-xs font-medium">
              {site.runtime === "docker" ? "Container" : "Process"}
            </label>
            <select
              id={`target-${site.id}`}
              value={target}
              onChange={(e) => setChosen(e.target.value)}
              className="w-full rounded-lg border border-foreground/25 bg-background px-3 py-2 text-sm"
            >
              {targets.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          </div>
          <div className="flex flex-wrap gap-2">
            {buttons.map((b) => (
              <button key={b.action} type="button" disabled={request.isPending} onClick={() => ask(b.action)} className={outlineButtonClass}>
                {b.label}
              </button>
            ))}
          </div>
        </div>
      )}
    </Card>
  );
}
