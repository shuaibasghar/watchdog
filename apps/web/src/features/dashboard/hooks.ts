"use client";

/**
 * Every dashboard screen reads and writes through these hooks.
 *
 * TODO(real API): today they call the dummy backend in `@/lib/mock/db`. When the endpoints
 * exist, replace each `queryFn` / `mutationFn` body with `apiFetch(...)` (or a Supabase read for
 * tables with row level security). The screens do not change.
 */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import * as backend from "@/lib/mock/db";
import type { MetricRange } from "@/types/dashboard";

const dash = ["dash"] as const;
const keys = {
  sites: [...dash, "sites"] as const,
  site: (id: string) => [...dash, "site", id] as const,
  metrics: (id: string, range: MetricRange) => [...dash, "metrics", id, range] as const,
  incidents: [...dash, "incidents"] as const,
  incident: (id: string) => [...dash, "incident", id] as const,
  commands: [...dash, "commands"] as const,
  audit: [...dash, "audit"] as const,
};

export const useSites = () => useQuery({ queryKey: keys.sites, queryFn: backend.listSites });

export const useSite = (id: string, enabled = true) =>
  useQuery({ queryKey: keys.site(id), queryFn: () => backend.getSite(id), enabled });

export const useMetrics = (id: string, range: MetricRange, enabled = true) =>
  useQuery({
    queryKey: keys.metrics(id, range),
    queryFn: () => backend.getMetrics(id, range),
    enabled,
    // Keep the old chart on screen while another range loads.
    placeholderData: keepPreviousData,
  });

export const useIncidents = () => useQuery({ queryKey: keys.incidents, queryFn: backend.listIncidents });

export const useIncident = (id: string) =>
  useQuery({ queryKey: keys.incident(id), queryFn: () => backend.getIncident(id) });

export const useCommands = () => useQuery({ queryKey: keys.commands, queryFn: backend.listCommands });

export const useAudit = () => useQuery({ queryKey: keys.audit, queryFn: backend.listAudit });

/** Number of requests waiting for the owner, for the badge in the menu. */
export function usePendingApprovals(): number {
  const { data } = useCommands();
  return data?.filter((c) => c.status === "pending_approval").length ?? 0;
}

/** After any change, every dashboard query is refreshed so the screens agree with each other. */
function useRefreshAll() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: dash });
}

export function useDecideCommand() {
  const refresh = useRefreshAll();
  return useMutation({
    mutationFn: (input: { id: string; decision: "approve" | "reject" }) =>
      backend.decideCommand(input.id, input.decision),
    onSettled: refresh,
  });
}

export function useSetActions() {
  const refresh = useRefreshAll();
  return useMutation({
    mutationFn: (input: { siteId: string; enabled: boolean }) => backend.setActionsEnabled(input.siteId, input.enabled),
    onSettled: refresh,
  });
}

export function useAddSite() {
  const refresh = useRefreshAll();
  return useMutation({ mutationFn: (hostname: string) => backend.addSite(hostname), onSettled: refresh });
}

export function useVerifySite() {
  const refresh = useRefreshAll();
  return useMutation({ mutationFn: (siteId: string) => backend.verifySite(siteId), onSettled: refresh });
}

export function useRotateToken() {
  const refresh = useRefreshAll();
  return useMutation({ mutationFn: (siteId: string) => backend.rotateToken(siteId), onSettled: refresh });
}

export function useScanSite() {
  const refresh = useRefreshAll();
  return useMutation({ mutationFn: (siteId: string) => backend.scanSite(siteId), onSettled: refresh });
}

export function useScanAll() {
  const refresh = useRefreshAll();
  return useMutation({ mutationFn: () => backend.scanAll(), onSettled: refresh });
}

export function useRemoveSite() {
  const refresh = useRefreshAll();
  return useMutation({ mutationFn: (siteId: string) => backend.removeSite(siteId), onSettled: refresh });
}

export function useAskAgent() {
  return useMutation({ mutationFn: (question: string) => backend.askAgent(question) });
}
