"use client";

import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useMemo } from "react";
import { isLive } from "@/lib/data-source";
import { getSupabase } from "@/lib/supabase/client";
import { useNow } from "@/lib/use-now";
import type { CollectorBeat, LiveEvent, LiveEventState } from "@/types/dashboard";
import { useLiveActivity } from "./hooks";

/** A collector that reported within this long is "live"; after it, "late". */
const FRESH_MS = 90_000;

function ago(iso: string | null, now: number): string {
  if (!iso) return "never";
  const s = Math.max(0, Math.round((now - Date.parse(iso)) / 1000));
  if (s < 5) return "just now";
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  return `${Math.floor(s / 3600)}h ago`;
}

/** When an agent step is written, ask for the feed at once instead of waiting for the next poll. */
function useInstantSteps() {
  const client = useQueryClient();
  useEffect(() => {
    if (!isLive) return;
    const supabase = getSupabase();
    const channel = supabase
      .channel("live-ops")
      .on("postgres_changes", { event: "INSERT", schema: "public", table: "agent_steps" }, () => void client.invalidateQueries({ queryKey: ["dash", "live"] }))
      .subscribe();
    return () => void supabase.removeChannel(channel);
  }, [client]);
}

// ---- small animated pieces

/** The state of one job, drawn: a spinner while it runs, a check that draws itself, a cross that shakes, a clock while it waits. */
export function StateIcon({ state, size = 18 }: { state: LiveEventState; size?: number }) {
  const ring = { running: "text-indigo-600", waiting: "text-amber-600", done: "text-emerald-600", failed: "text-red-600" }[state];
  return (
    <span className={`relative inline-grid shrink-0 place-items-center ${ring}`} style={{ width: size, height: size }} aria-label={state} role="img">
      <svg viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round">
        {state === "running" && (
          <>
            <circle cx="12" cy="12" r="9" opacity="0.18" />
            <path className="spin" style={{ transformOrigin: "12px 12px" }} d="M21 12a9 9 0 0 0-9-9" />
          </>
        )}
        {state === "waiting" && (
          <>
            <circle cx="12" cy="12" r="9" opacity="0.25" />
            <path d="M12 7v5l3 2" />
          </>
        )}
        {state === "done" && (
          <>
            <circle cx="12" cy="12" r="9" opacity="0.2" />
            <path className="draw" d="M7.5 12.5l3 3 6-6.5" />
          </>
        )}
        {state === "failed" && (
          <g className="shake">
            <circle cx="12" cy="12" r="9" opacity="0.2" />
            <path className="draw" d="M9 9l6 6M15 9l-6 6" />
          </g>
        )}
      </svg>
    </span>
  );
}

/** The agent's face: a gradient orb; while it works, three dots circle it. */
function AgentOrb({ busy }: { busy: boolean }) {
  return (
    <span aria-hidden className="relative grid size-9 shrink-0 place-items-center">
      <span className="absolute inset-0 rounded-full bg-gradient-to-br from-indigo-500 via-violet-500 to-teal-400 shadow-[0_6px_16px_-4px_rgba(79,70,229,0.6)]" />
      <svg viewBox="0 0 24 24" className="relative size-4 text-white" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round">
        <path d="M9 3.5a3 3 0 0 0-3 3v.2A3 3 0 0 0 4 9.5a3 3 0 0 0 .8 2A3 3 0 0 0 6 16.8V17a3 3 0 0 0 6 0V6.5a3 3 0 0 0-3-3zM15 3.5a3 3 0 0 1 3 3v.2a3 3 0 0 1 2 2.8 3 3 0 0 1-.8 2 3 3 0 0 1-1.2 5.3V17a3 3 0 0 1-6 0" />
      </svg>
      {busy && (
        <span className="absolute inset-0 grid place-items-center">
          {[0, 0.6, 1.2].map((delay) => (
            <span key={delay} className="orbit absolute size-1.5 rounded-full bg-teal-400" style={{ animationDelay: `-${delay}s` }} />
          ))}
        </span>
      )}
    </span>
  );
}

/** A radar that sweeps while the collector works on a job. */
function Radar({ active }: { active: boolean }) {
  return (
    <svg aria-hidden viewBox="0 0 36 36" className="size-9 shrink-0">
      <circle cx="18" cy="18" r="16" fill="#ecfeff" stroke="rgba(13,148,136,0.3)" />
      <circle cx="18" cy="18" r="10" fill="none" stroke="rgba(13,148,136,0.25)" />
      <circle cx="18" cy="18" r="4" fill="none" stroke="rgba(13,148,136,0.25)" />
      {active && (
        <g className="sweep">
          <path d="M18 18 L18 2 A16 16 0 0 1 32 10 Z" fill="rgba(13,148,136,0.35)" />
        </g>
      )}
      <circle cx="18" cy="18" r="2" fill="#0d9488" />
    </svg>
  );
}

/** The heartbeat of one collector: a moving EKG line while it reports. */
function Heartbeat({ beat, now }: { beat: CollectorBeat; now: number }) {
  const fresh = beat.at !== null && now - Date.parse(beat.at) < FRESH_MS;
  const colour = !fresh ? "#b45309" : beat.up === false ? "#dc2626" : "#047857";
  const word = !fresh ? "late" : beat.up === false ? "site down" : "live";
  return (
    <li className="slide-in rounded-2xl border border-edge bg-white/70 p-3">
      <div className="flex items-center justify-between gap-2">
        <span className="truncate text-[13px] font-semibold">{beat.site}</span>
        <span className="flex items-center gap-1.5 text-[11px] font-semibold" style={{ color: colour }}>
          <span className="relative inline-flex size-2">
            {fresh && <span className="ping-ring absolute inset-0 rounded-full" style={{ background: colour }} />}
            <span className="relative size-2 rounded-full" style={{ background: colour }} />
          </span>
          {word}
        </span>
      </div>
      <svg aria-hidden viewBox="0 0 120 24" className="mt-1 h-6 w-full" preserveAspectRatio="none">
        <path d="M0 12 H30 L36 4 L42 20 L48 12 H70 L76 6 L82 18 L88 12 H120" fill="none" stroke={colour} strokeOpacity="0.18" strokeWidth="2" />
        {fresh && <path className="ekg" d="M0 12 H30 L36 4 L42 20 L48 12 H70 L76 6 L82 18 L88 12 H120" fill="none" stroke={colour} strokeWidth="2" strokeLinecap="round" />}
      </svg>
      <div className="mt-1 grid grid-cols-3 gap-2 text-[11px] text-dim">
        <Gauge label="CPU" value={beat.cpu} />
        <Gauge label="RAM" value={beat.ram} />
        <span className="text-right">
          <span className="font-mono font-semibold text-foreground">{beat.responseMs === null ? "-" : `${beat.responseMs}ms`}</span>
          <br />
          {ago(beat.at, now)}
        </span>
      </div>
    </li>
  );
}

function Gauge({ label, value }: { label: string; value: number | null }) {
  const pct = value === null ? 0 : Math.max(0, Math.min(100, value));
  const colour = pct >= 85 ? "bg-red-500" : pct >= 70 ? "bg-amber-500" : "bg-indigo-500";
  return (
    <span>
      <span className="flex justify-between">
        <span>{label}</span>
        <span className="font-mono font-semibold text-foreground">{value === null ? "-" : `${Math.round(pct)}%`}</span>
      </span>
      <span className="mt-0.5 block h-1.5 overflow-hidden rounded-full bg-slate-200">
        <span className={`block h-full rounded-full transition-[width] duration-700 ease-out ${colour}`} style={{ width: `${pct}%` }} />
      </span>
    </span>
  );
}

// ---- the panel

type Run = { run: LiveEvent; steps: LiveEvent[] };

/**
 * Everything working in the background, live: the agent and each tool it calls, the collector's jobs, the actions that run,
 * and every collector's heartbeat. New items pop in, running ones spin or sweep, finished ones draw a check.
 */
export function LiveOps({ compact = false }: { compact?: boolean }) {
  useInstantSteps();
  const live = useLiveActivity();
  const now = useNow(1000);
  const events = useMemo(() => live.data?.events ?? [], [live.data]);

  const runs: Run[] = useMemo(() => {
    const byRun = new Map<string, LiveEvent[]>();
    for (const e of events) if (e.kind === "tool" && e.runId) byRun.set(e.runId, [...(byRun.get(e.runId) ?? []), e]);
    return events
      .filter((e) => e.kind === "agent")
      .slice(0, compact ? 2 : 4)
      .map((run) => ({ run, steps: (byRun.get(run.runId ?? "") ?? []).sort((a, b) => Date.parse(a.at) - Date.parse(b.at)) }));
  }, [events, compact]);
  const jobs = events.filter((e) => e.kind === "probe" || e.kind === "command").slice(0, compact ? 4 : 8);
  const running = events.filter((e) => e.state === "running").length;

  return (
    <section aria-label="Live operations" className="space-y-5">
      <header className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <span className="grid size-8 place-items-center rounded-xl bg-gradient-to-br from-indigo-500 to-teal-500 text-white shadow-md">
            <svg viewBox="0 0 24 24" className="size-4" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
              <path className="ekg" d="M2 12h4l3-8 4 16 3-8h6" />
            </svg>
          </span>
          <div>
            <h2 className="text-sm font-bold">Live Ops</h2>
            <p className="text-[11px] text-dim">agents, tools and collectors at work</p>
          </div>
        </div>
        <span aria-live="polite" className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-bold ${running ? "bg-indigo-600 text-white" : "bg-slate-100 text-slate-600"}`}>
          {running ? <StateIcon state="running" size={12} /> : null}
          {running ? `${running} running` : "idle"}
        </span>
      </header>

      {live.isError && !live.data && <p className="text-xs text-red-700">Could not load the live feed. It tries again by itself.</p>}

      <div>
        <h3 className="mb-2 flex items-center justify-between text-[11px] font-bold uppercase tracking-wider text-dim">
          Agent
          <Link href="/runs" className="rounded-lg px-1.5 py-0.5 text-[11px] font-bold tracking-normal text-indigo-700 normal-case hover:bg-indigo-50">
            Every step &rarr;
          </Link>
        </h3>
        {runs.length === 0 ? (
          <p className="rounded-2xl border border-dashed border-edge p-3 text-xs text-dim">No question asked yet. Ask the assistant anything and watch it work here.</p>
        ) : (
          <ul className="space-y-2.5">
            {runs.map(({ run, steps }) => (
              <li key={run.id} className={`pop-in overflow-hidden rounded-2xl border bg-white/80 p-3 ${run.state === "running" ? "border-indigo-300 shadow-[0_8px_24px_-10px_rgba(79,70,229,0.5)]" : "border-edge"}`}>
                <div className="flex items-start gap-2.5">
                  <AgentOrb busy={run.state === "running"} />
                  <div className="min-w-0 flex-1">
                    <p className="flex items-center justify-between gap-2 text-[13px] font-semibold">
                      <span className="truncate">{run.title}</span>
                      <span className="shrink-0 text-[11px] font-medium text-dim">{ago(run.at, now)}</span>
                    </p>
                    <p className="truncate text-xs text-dim" title={run.detail}>
                      {run.site ? `${run.site} · ` : ""}
                      {run.detail}
                    </p>
                  </div>
                </div>
                {run.state === "running" && (
                  <div className="mt-2 h-1 overflow-hidden rounded-full bg-indigo-100">
                    <div className="indeterminate h-full w-2/5 rounded-full bg-gradient-to-r from-indigo-500 to-teal-400" />
                  </div>
                )}
                {steps.length > 0 && (
                  <ol className="mt-2.5 space-y-1.5 border-l-2 border-indigo-100 pl-3">
                    {steps.slice(compact ? -3 : -6).map((step) => (
                      <li key={step.id} className="slide-in flex items-start gap-2 text-xs">
                        <StateIcon state={step.state} size={15} />
                        <span className="min-w-0 flex-1">
                          <code className="rounded-md bg-indigo-50 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-indigo-700">{step.title}</code>
                          {step.durationMs ? <span className="ml-1.5 text-[11px] text-dim">{step.durationMs} ms</span> : null}
                          {step.detail && <span className="mt-0.5 block truncate text-dim" title={step.detail}>{step.detail}</span>}
                        </span>
                      </li>
                    ))}
                  </ol>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>

      <div>
        <h3 className="mb-2 text-[11px] font-bold uppercase tracking-wider text-dim">Background jobs</h3>
        {jobs.length === 0 ? (
          <p className="rounded-2xl border border-dashed border-edge p-3 text-xs text-dim">Nothing running. Live server reads and approved actions show up here.</p>
        ) : (
          <ul className="space-y-2">
            {jobs.map((job) => (
              <li key={job.id} className="pop-in flex items-center gap-2.5 rounded-2xl border border-edge bg-white/80 p-2.5">
                {job.kind === "probe" ? (
                  <Radar active={job.state === "running" || job.state === "waiting"} />
                ) : (
                  <span aria-hidden className="grid size-9 shrink-0 place-items-center rounded-full bg-amber-50 text-amber-700 ring-1 ring-amber-200">
                    <svg viewBox="0 0 24 24" className={`size-4 ${job.state === "running" ? "spin" : ""}`} fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round">
                      <path d="M12 2v3M12 19v3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M2 12h3M19 12h3M4.9 19.1L7 17M17 7l2.1-2.1" />
                    </svg>
                  </span>
                )}
                <div className="min-w-0 flex-1">
                  <p className="flex items-center justify-between gap-2 text-xs font-semibold">
                    <span className="truncate">
                      <span className="mr-1 text-[11px] font-bold uppercase text-dim">{job.kind === "probe" ? "collector" : "action"}</span>
                      {job.title}
                    </span>
                    <StateIcon state={job.state} size={15} />
                  </p>
                  <p className="truncate text-[11px] text-dim" title={job.detail}>
                    {job.site ? `${job.site} · ` : ""}
                    {job.detail} · {ago(job.at, now)}
                  </p>
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div>
        <h3 className="mb-2 text-[11px] font-bold uppercase tracking-wider text-dim">Collectors</h3>
        {(live.data?.beats ?? []).length === 0 ? (
          <p className="rounded-2xl border border-dashed border-edge p-3 text-xs text-dim">No collector has reported yet.</p>
        ) : (
          <ul className="space-y-2">
            {(live.data?.beats ?? []).map((beat) => (
              <Heartbeat key={beat.siteId} beat={beat} now={now} />
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

/** One line for the top bar: how many jobs run and the newest thing that happened. */
export function LiveTicker() {
  const live = useLiveActivity();
  const now = useNow(1000);
  const events = live.data?.events.filter((e) => e.kind !== "collector") ?? [];
  const running = events.filter((e) => e.state === "running").length;
  const latest = events[0];
  return (
    <div className="flex min-w-0 items-center gap-2.5 text-xs">
      <span className={`inline-flex shrink-0 items-center gap-1.5 rounded-full px-2.5 py-1 font-bold ${running ? "bg-indigo-600 text-white" : "bg-emerald-50 text-emerald-800 ring-1 ring-emerald-200"}`}>
        <span className="relative inline-flex size-2">
          <span className={`ping-ring absolute inset-0 rounded-full ${running ? "bg-white" : "bg-emerald-500"}`} />
          <span className={`relative size-2 rounded-full ${running ? "bg-white" : "bg-emerald-500"}`} />
        </span>
        {running ? `${running} working` : "All quiet"}
      </span>
      {latest && (
        <span key={latest.id} className="slide-in hidden min-w-0 truncate text-dim sm:inline">
          <span className="font-semibold text-foreground">{latest.title}</span> · {latest.site ?? ""} · {ago(latest.at, now)}
        </span>
      )}
    </div>
  );
}
