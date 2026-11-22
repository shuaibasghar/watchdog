"use client";

import { outlineButtonClass } from "@/components/ui/card";
import { isLive } from "@/lib/data-source";
import { useToast } from "@/components/ui/toast";
import type { ScanResult } from "@/types/dashboard";
import { useScanAll, useScanSite } from "./hooks";

/** Check one site right now (when `siteId` is given) or every verified site. */
export function ScanButton({ siteId }: { siteId?: string }) {
  const toast = useToast();
  const scanOne = useScanSite();
  const scanEvery = useScanAll();
  const busy = scanOne.isPending || scanEvery.isPending;

  // A real scan needs the collector to run it, which is not built yet.
  if (isLive) return null;

  function report(results: ScanResult[]) {
    const bad = results.filter((r) => r.status !== "up");
    if (results.length === 1) {
      const [r] = results;
      if (r.status === "up") toast.success(`${r.siteName} is up${r.responseMs === null ? "" : `, replied in ${r.responseMs} ms`}.`);
      else if (r.status === "degraded") toast.error(`${r.siteName} is slow (${r.responseMs} ms).`);
      else if (r.status === "unknown") toast.error(`${r.siteName}: the collector is not reporting, so its status is unknown.`);
      else toast.error(`${r.siteName} is not answering.`);
    } else if (bad.length === 0) {
      toast.success(`Scanned ${results.length} sites. All are up.`);
    } else {
      toast.error(`Scanned ${results.length} sites. Need attention: ${bad.map((r) => `${r.siteName} (${r.status})`).join(", ")}.`);
    }
  }

  function scan() {
    if (busy) return;
    const options = { onError: (error: Error) => toast.error(error.message) };
    if (siteId) scanOne.mutate(siteId, { ...options, onSuccess: (result) => report([result]) });
    else scanEvery.mutate(undefined, { ...options, onSuccess: report });
  }

  return (
    <button type="button" onClick={scan} disabled={busy} className={outlineButtonClass}>
      {busy ? "Scanning..." : siteId ? "Scan now" : "Scan all"}
    </button>
  );
}
