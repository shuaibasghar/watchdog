"use client";

import { useState } from "react";
import { buttonClass, outlineButtonClass } from "@/components/ui/card";
import { useToast } from "@/components/ui/toast";
import { describeAction } from "@/lib/format";
import type { CommandAction } from "@/types/dashboard";
import { useDecideCommand } from "./hooks";

export type RequestCardData = {
  id: string;
  site: string;
  action: CommandAction;
  target: string;
  minutesLeft: number;
  /** The first characters of the id, which can also be typed: `approve a1b2c3`. */
  code?: string;
};

const SAYS = { approve: "Approved. The collector runs it next and checks that the site answers.", reject: "Rejected. Nothing was run." } as const;

/**
 * A request for an action, with an Approve and a Reject button, like the buttons of a WhatsApp message. It does the
 * same thing as the Approvals page: approving asks once more, and the server checks the rules again.
 */
export function RequestCard({ request, compact = false }: { request: RequestCardData; compact?: boolean }) {
  const toast = useToast();
  const decide = useDecideCommand();
  const [confirming, setConfirming] = useState(false);
  const [done, setDone] = useState<"approve" | "reject" | null>(null);

  function run(decision: "approve" | "reject") {
    decide.mutate(
      { id: request.id, decision },
      {
        onSuccess: () => {
          setDone(decision);
          setConfirming(false);
        },
        onError: (error) => {
          setConfirming(false);
          toast.error(error.message);
        },
      },
    );
  }

  return (
    <div className={`rounded-xl border border-amber-500/50 ${compact ? "p-2.5" : "p-3"} text-sm`}>
      <p className="font-medium">{describeAction(request.action, request.target)}</p>
      <p className="text-xs opacity-60">
        {request.site} · about {request.minutesLeft} min left{request.code ? ` · code ${request.code}` : ""}
      </p>
      {done ? (
        <p role="status" className="mt-2 text-xs">
          {SAYS[done]}
        </p>
      ) : confirming ? (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <span className="text-xs">Run it now?</span>
          <button type="button" disabled={decide.isPending} onClick={() => run("approve")} className={buttonClass}>
            {decide.isPending ? "Working..." : "Yes, run it"}
          </button>
          <button type="button" disabled={decide.isPending} onClick={() => setConfirming(false)} className={outlineButtonClass}>
            Cancel
          </button>
        </div>
      ) : (
        <div className="mt-2 flex gap-2">
          <button type="button" disabled={decide.isPending} onClick={() => setConfirming(true)} className={buttonClass}>
            Approve
          </button>
          <button type="button" disabled={decide.isPending} onClick={() => run("reject")} className={outlineButtonClass}>
            Reject
          </button>
        </div>
      )}
    </div>
  );
}
