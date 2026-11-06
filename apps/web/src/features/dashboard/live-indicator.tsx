"use client";

import { shortAgo } from "@/lib/format";
import { useNow } from "@/lib/use-now";

/**
 * "Live" with a dot and "Updated 5s ago". If the last refresh failed, or the browser is offline,
 * it says the connection is lost and how old the data on screen is.
 */
export function LiveIndicator({
  updatedAt,
  failed,
  paused,
}: {
  /** Epoch ms of the last good refresh, 0 if there has been none. */
  updatedAt: number;
  failed: boolean;
  paused: boolean;
}) {
  const now = useNow(1000);
  const lost = failed || paused;
  const age = updatedAt > 0 ? shortAgo(new Date(updatedAt).toISOString(), now) : null;

  return (
    <p
      role="status"
      className={`inline-flex items-center gap-2 text-xs ${lost ? "font-medium text-red-600 dark:text-red-400" : "opacity-70"}`}
    >
      <span aria-hidden className={`size-2 rounded-full ${lost ? "bg-red-600" : "animate-pulse bg-green-600"}`} />
      {lost ? "Connection lost" : "Live"}
      {age && <span className="opacity-70">· {lost ? `showing data from ${age}` : `Updated ${age}`}</span>}
    </p>
  );
}
