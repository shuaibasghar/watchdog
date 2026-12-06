"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { isLive } from "@/lib/data-source";
import { getSupabase } from "@/lib/supabase/client";

/** Wait a moment after a change so a burst of updates causes one refresh, not many. */
const REFRESH_DELAY_MS = 500;

/**
 * In live mode, refresh the dashboard as soon as a site's status or an incident changes in the
 * database (Supabase Realtime), instead of waiting for the next timed refresh. Realtime only
 * sends rows the logged-in user may read, because row level security applies to it as well.
 */
export function useRealtimeSync() {
  const queryClient = useQueryClient();

  useEffect(() => {
    if (!isLive) return;
    const supabase = getSupabase();
    let timer: ReturnType<typeof setTimeout> | null = null;

    // Only what a change can touch is asked again. Every sample of every site updates site_status (each 30 s), and asking the
    // WHOLE dashboard again for each of them made the pages slow; now a sample refreshes the site list and that site's page only.
    const pending = new Set<string>();
    const refresh = (...groups: string[]) => {
      for (const group of groups) pending.add(group);
      if (timer) return;
      timer = setTimeout(() => {
        timer = null;
        const now = [...pending];
        pending.clear();
        for (const group of now) void queryClient.invalidateQueries({ queryKey: ["dash", group] });
      }, REFRESH_DELAY_MS);
    };

    const channel = supabase
      .channel("dashboard-live")
      .on("postgres_changes", { event: "*", schema: "public", table: "site_status" }, () => refresh("sites", "site"))
      .on("postgres_changes", { event: "*", schema: "public", table: "incidents" }, () => refresh("incidents", "incident", "timeline", "sites", "site"))
      .on("postgres_changes", { event: "*", schema: "public", table: "commands" }, () => refresh("commands", "timeline", "runs", "live", "audit"))
      .on("postgres_changes", { event: "*", schema: "public", table: "site_services" }, () => refresh("site"))
      // A new step of the agent: only the run record and Live Ops are asked again, at once, so each step shows as it happens.
      .on("postgres_changes", { event: "INSERT", schema: "public", table: "agent_steps" }, () => {
        void queryClient.invalidateQueries({ queryKey: ["dash", "runs"] });
        void queryClient.invalidateQueries({ queryKey: ["dash", "live"] });
      })
      .subscribe();

    return () => {
      if (timer) clearTimeout(timer);
      void supabase.removeChannel(channel);
    };
  }, [queryClient]);
}
