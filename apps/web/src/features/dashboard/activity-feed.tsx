"use client";

import Link from "next/link";
import { Card } from "@/components/ui/card";
import { Empty, LoadError, Loading } from "@/components/ui/query-state";
import { shortAgo } from "@/lib/format";
import { useNow } from "@/lib/use-now";
import { useAudit } from "./hooks";

const ITEMS_SHOWN = 6;

/** The colour of the dot in front of an entry: green for what worked or was approved, red for what was rejected or failed. */
function dotFor(event: string): string {
  const text = event.toLowerCase();
  if (/reject|fail|refus|error/.test(text)) return "bg-neon-red shadow-[0_0_8px_var(--red)]";
  if (/approved|verified|restarted|succeeded|done/.test(text)) return "bg-neon-green shadow-[0_0_8px_var(--green)]";
  if (/attack|suspect|warn|slow|expir/.test(text)) return /expired/.test(text) ? "bg-slate-500" : "bg-neon-amber shadow-[0_0_8px_var(--amber)]";
  return "bg-cyan shadow-[0_0_8px_var(--cyan)]";
}

/** The newest few entries of the audit log: what the agent and the owners did. */
export function ActivityFeed() {
  const audit = useAudit();
  const now = useNow(5000);

  return (
    <Card>
      <div className="mb-4 flex items-center justify-between">
        <h2 className="text-[15px] font-semibold">Recent activity</h2>
        <Link href="/audit" className="text-[13px] text-cyan hover:underline">
          Full audit log →
        </Link>
      </div>

      {audit.isPending && <Loading label="Loading activity..." />}
      {audit.isError && <LoadError onRetry={() => audit.refetch()} />}
      {audit.isSuccess && audit.data.length === 0 && <Empty>Nothing has happened yet.</Empty>}
      {audit.isSuccess && audit.data.length > 0 && (
        <ul>
          {audit.data.slice(0, ITEMS_SHOWN).map((entry) => (
            <li key={entry.id} className="flex gap-3.5 border-b border-white/5 py-3 last:border-b-0">
              <span aria-hidden className={`mt-1.5 size-2 shrink-0 rounded-full ${dotFor(entry.event)}`} />
              <div>
                <p className="text-[13.5px] font-medium">{entry.event}</p>
                <p className="text-[12.5px] leading-snug text-dim">{entry.detail}</p>
                <p className="mt-0.5 text-[11px] text-slate-500">
                  {entry.actor} · {shortAgo(entry.at, now)}
                </p>
              </div>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
