"use client";

import Link from "next/link";
import { Card } from "@/components/ui/card";
import { Empty, LoadError, Loading } from "@/components/ui/query-state";
import { shortAgo } from "@/lib/format";
import { useNow } from "@/lib/use-now";
import { useAudit } from "./hooks";

const ITEMS_SHOWN = 6;

/** The newest few entries of the audit log: what the agent and the owners did. */
export function ActivityFeed() {
  const audit = useAudit();
  const now = useNow(5000);

  return (
    <Card>
      <div className="mb-3 flex items-center justify-between">
        <h2 className="font-semibold">Recent activity</h2>
        <Link href="/approvals" className="text-xs underline opacity-70 hover:opacity-100">
          Full audit log
        </Link>
      </div>

      {audit.isPending && <Loading label="Loading activity..." />}
      {audit.isError && <LoadError onRetry={() => audit.refetch()} />}
      {audit.isSuccess && audit.data.length === 0 && <Empty>Nothing has happened yet.</Empty>}
      {audit.isSuccess && audit.data.length > 0 && (
        <ul className="space-y-3">
          {audit.data.slice(0, ITEMS_SHOWN).map((entry) => (
            <li key={entry.id} className="text-sm">
              <p>
                <span className="font-medium">{entry.event}</span>
              </p>
              <p className="text-xs opacity-70">{entry.detail}</p>
              <p className="text-xs opacity-50">
                {entry.actor} · {shortAgo(entry.at, now)}
              </p>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
