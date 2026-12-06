"use client";

/**
 * Every dashboard screen reads and writes through these hooks.
 *
 * TODO(real API): today they call the dummy backend in `@/lib/mock/db`. When the endpoints
 * exist, replace each `queryFn` / `mutationFn` body with `apiFetch(...)` (or a Supabase read for
 * tables with row level security). The screens do not change.
 */
import { keepPreviousData, useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { backend } from "@/lib/backend";
import type { AiProviderId, AlertSettings, ClearLevel, ChatTurn, CommandAction, MetricRange, Proxy, Runtime, TraceStep } from "@/types/dashboard";

const dash = ["dash"] as const;
/** How often the live screens ask again. The real API will use Supabase Realtime instead. */
const LIVE_REFRESH_MS = 10_000;

const keys = {
  sites: [...dash, "sites"] as const,
  site: (id: string) => [...dash, "site", id] as const,
  metrics: (id: string, range: MetricRange) => [...dash, "metrics", id, range] as const,
  incidents: [...dash, "incidents"] as const,
  incident: (id: string) => [...dash, "incident", id] as const,
  commands: [...dash, "commands"] as const,
  audit: [...dash, "audit"] as const,
  settings: [...dash, "settings"] as const,
  ai: [...dash, "ai"] as const,
  people: [...dash, "people"] as const,
  whatsapp: [...dash, "whatsapp"] as const,
  history: [...dash, "history"] as const,
  timeline: (id: string) => [...dash, "timeline", id] as const,
  updates: (id: string) => [...dash, "updates", id] as const,
  libraries: (id: string) => [...dash, "libraries", id] as const,
  profile: (id: string) => [...dash, "profile", id] as const,
};

/** The Live Ops feed: asked again every 5 seconds while it is on screen, and at once when an agent step or an action changes (Realtime). */
export const useLiveActivity = () =>
  useQuery({ queryKey: [...dash, "live"], queryFn: backend.getLiveActivity, refetchInterval: 5000, placeholderData: keepPreviousData });

export const useSites = () =>
  useQuery({ queryKey: keys.sites, queryFn: backend.listSites, refetchInterval: LIVE_REFRESH_MS });

export const useSite = (id: string, enabled = true) =>
  useQuery({ queryKey: keys.site(id), queryFn: () => backend.getSite(id), enabled });

export const useMetrics = (id: string, range: MetricRange, enabled = true) =>
  useQuery({
    queryKey: keys.metrics(id, range),
    queryFn: () => backend.getMetrics(id, range),
    enabled,
    // New points appear on the right while the page is open.
    refetchInterval: LIVE_REFRESH_MS,
    // Keep the old chart on screen while another range loads.
    placeholderData: keepPreviousData,
  });

export const useIncidents = () => useQuery({ queryKey: keys.incidents, queryFn: backend.listIncidents });

/** The saved conversations (WhatsApp and the dashboard chat), newest first, 30 at a time. */
export const useChatHistory = () =>
  useInfiniteQuery({
    queryKey: keys.history,
    queryFn: ({ pageParam }) => backend.getChatHistory(30, pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.nextBefore ?? undefined,
    refetchInterval: LIVE_REFRESH_MS,
  });

export const useIncidentTimeline = (id: string) => useQuery({ queryKey: keys.timeline(id), queryFn: () => backend.getIncidentTimeline(id) });

/** Every agent run for one incident, with steps and tools (asked again while the page is open, so a new diagnosis shows up). */
export const useIncidentRuns = (id: string) =>
  useQuery({ queryKey: [...dash, "runs", "incident", id], queryFn: () => backend.getIncidentRuns(id), refetchInterval: 15_000 });

/** How a resolved incident ended (null while it is open). */
export const useIncidentRecovery = (id: string, resolved: boolean) =>
  useQuery({ queryKey: [...dash, "incident", id, "recovery"], queryFn: () => backend.getIncidentRecovery(id), enabled: resolved });

/** Ask the agent to investigate an incident now. */
export function useDiagnoseIncident(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => backend.diagnoseIncident(id),
    onSettled: () => {
      void client.invalidateQueries({ queryKey: keys.incident(id) });
      void client.invalidateQueries({ queryKey: keys.timeline(id) });
      void client.invalidateQueries({ queryKey: [...dash, "runs"] });
    },
  });
}

export const useServerUpdates = (siteId: string) =>
  useQuery({ queryKey: keys.updates(siteId), queryFn: () => backend.getServerUpdates(siteId), refetchInterval: LIVE_REFRESH_MS });

export const useDeployProfile = (siteId: string) =>
  useQuery({ queryKey: keys.profile(siteId), queryFn: () => backend.getDeployProfile(siteId), refetchInterval: LIVE_REFRESH_MS });

export const useSiteLibraries = (siteId: string) =>
  useQuery({ queryKey: keys.libraries(siteId), queryFn: () => backend.getSiteLibraries(siteId), refetchInterval: LIVE_REFRESH_MS });

export const useIncident = (id: string) =>
  useQuery({ queryKey: keys.incident(id), queryFn: () => backend.getIncident(id) });

// Refreshed on a timer so an approval given on WhatsApp shows up here too.
export const useCommands = () =>
  useQuery({ queryKey: keys.commands, queryFn: backend.listCommands, refetchInterval: LIVE_REFRESH_MS });

export const useAudit = () =>
  useQuery({ queryKey: keys.audit, queryFn: backend.listAudit, refetchInterval: LIVE_REFRESH_MS });

export const useSettings = () => useQuery({ queryKey: keys.settings, queryFn: backend.getSettings });

export const useAiSettings = () => useQuery({ queryKey: keys.ai, queryFn: backend.getAiSettings });

export const useWhatsappStatus = () =>
  useQuery({ queryKey: keys.whatsapp, queryFn: backend.getWhatsappStatus, refetchInterval: LIVE_REFRESH_MS });

export function useCheckWhatsapp() {
  return useMutation({ mutationFn: () => backend.checkWhatsapp() });
}

export function useSendWhatsappTest() {
  const queryClient = useQueryClient();
  return useMutation({ mutationFn: () => backend.sendWhatsappTest(), onSettled: () => queryClient.invalidateQueries({ queryKey: keys.whatsapp }) });
}

export const usePeople = () => useQuery({ queryKey: keys.people, queryFn: backend.listPeople });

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
    mutationFn: (input: { id: string; decision: "approve" | "reject"; via?: "dashboard" | "whatsapp" }) =>
      backend.decideCommand(input.id, input.decision, input.via),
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

export function useSetDeploys() {
  const refresh = useRefreshAll();
  return useMutation({
    mutationFn: (input: { siteId: string; enabled: boolean }) => backend.setDeploysEnabled(input.siteId, input.enabled),
    onSettled: refresh,
  });
}

export function useSetCodeAccess() {
  const refresh = useRefreshAll();
  return useMutation({
    mutationFn: (input: { siteId: string; enabled: boolean }) => backend.setCodeAccess(input.siteId, input.enabled),
    onSettled: refresh,
  });
}

export function useSetCollectorPaused() {
  const refresh = useRefreshAll();
  return useMutation({
    mutationFn: (input: { siteId: string; paused: boolean }) => backend.setCollectorPaused(input.siteId, input.paused),
    onSettled: refresh,
  });
}

/** Frees database space. Everything shown in the dashboard is loaded again afterwards. */
export function useClearData() {
  const refresh = useRefreshAll();
  return useMutation({
    mutationFn: (input: { level: ClearLevel; confirm: string }) => backend.clearData(input.level, input.confirm),
    onSettled: refresh,
  });
}

export function useAddSite() {
  const refresh = useRefreshAll();
  return useMutation({
    mutationFn: (input: { hostname: string; runtime: Runtime; proxy: Proxy }) =>
      backend.addSite(input.hostname, input.runtime, input.proxy),
    onSettled: refresh,
  });
}

export function useVerifySite() {
  const refresh = useRefreshAll();
  return useMutation({ mutationFn: (siteId: string) => backend.verifySite(siteId), onSettled: refresh });
}

export function useStartReverify() {
  const refresh = useRefreshAll();
  return useMutation({ mutationFn: (siteId: string) => backend.startReverify(siteId), onSettled: refresh });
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
  return useMutation({
    mutationFn: (input: { question: string; siteId?: string; onStep?: (step: TraceStep) => void; history?: ChatTurn[] }) =>
      backend.askAgentStreaming(input.question, input.siteId, input.onStep, input.history),
  });
}

export function useRequestAction() {
  const refresh = useRefreshAll();
  return useMutation({
    mutationFn: (input: { siteId: string; action: CommandAction; target: string }) =>
      backend.requestAction(input.siteId, input.action, input.target),
    onSettled: refresh,
  });
}

export function useSetAllowedTargets() {
  const refresh = useRefreshAll();
  return useMutation({
    mutationFn: (input: { siteId: string; targets: string[] }) => backend.setAllowedTargets(input.siteId, input.targets),
    onSettled: refresh,
  });
}

export function useSaveAiSettings() {
  const refresh = useRefreshAll();
  return useMutation({ mutationFn: (input: { provider: AiProviderId; model: string }) => backend.saveAiSettings(input.provider, input.model), onSettled: refresh });
}

export function useSaveSettings() {
  const refresh = useRefreshAll();
  return useMutation({ mutationFn: (next: AlertSettings) => backend.saveSettings(next), onSettled: refresh });
}

export function useAddPerson() {
  const refresh = useRefreshAll();
  return useMutation({
    mutationFn: (input: { name: string; phone: string }) => backend.addPerson(input),
    onSettled: refresh,
  });
}

export function useRemovePerson() {
  const refresh = useRefreshAll();
  return useMutation({ mutationFn: (id: string) => backend.removePerson(id), onSettled: refresh });
}

export function useUpdatePerson() {
  const refresh = useRefreshAll();
  return useMutation({
    mutationFn: (input: { id: string; name?: string; phone?: string }) => backend.updatePerson(input.id, { name: input.name, phone: input.phone }),
    onSettled: refresh,
  });
}

/** Every message and what the agent did for it: asked again every 3 seconds, so a run that is working shows each step as it comes. */
export const useAgentRuns = () =>
  useQuery({ queryKey: [...dash, "runs"], queryFn: () => backend.listAgentRuns(), refetchInterval: 6000, placeholderData: keepPreviousData });

/** The language model's use over the last `days` days (tokens, cost, provider and model), asked again every 15 seconds. */
export const useAiUsage = (days: number) =>
  useQuery({ queryKey: [...dash, "ai-usage", days], queryFn: () => backend.getAiUsage(days), refetchInterval: 15_000, placeholderData: keepPreviousData });
