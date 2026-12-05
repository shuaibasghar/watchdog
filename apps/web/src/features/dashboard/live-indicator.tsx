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
      className={`inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-[13px] font-semibold shadow-sm ${
        lost ? "border-red-200 bg-red-50 text-red-700" : "border-emerald-200 bg-white text-emerald-800"
      }`}
    >
      <span aria-hidden className="relative inline-flex size-2">
        {!lost && <span className="ping-ring absolute inset-0 rounded-full bg-emerald-500" />}
        <span className={`relative size-2 rounded-full ${lost ? "bg-red-500" : "bg-emerald-500"}`} />
      </span>
      {lost ? "Connection lost" : "Live"}
      {age && <span className="opacity-70">· {lost ? `showing data from ${age}` : `Updated ${age}`}</span>}
    </p>
  );
}
