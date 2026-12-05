"use client";

import { useMemo, useState } from "react";
import { PageHeader } from "@/components/ui/card";
import { WatchDogLoader } from "@/components/ui/loader";
import { Empty, LoadError, Loading } from "@/components/ui/query-state";
import { Badge } from "@/components/ui/status-badge";
import { PIPELINE, STEP_ROLES } from "@/lib/agent-roles";
import { useNow } from "@/lib/use-now";
import type { AgentRunRecord, AgentRunStep } from "@/types/dashboard";
import { useAgentRuns } from "./hooks";
import { StateIcon } from "./live-ops";

const CHANNEL: Record<AgentRunRecord["channel"], { label: string; tone: "cyan" | "green" | "amber" }> = {
  web: { label: "Dashboard chat", tone: "cyan" },
  whatsapp: { label: "WhatsApp", tone: "green" },
  incident: { label: "Incident", tone: "amber" },
};

const OUTCOME: Record<string, string> = {
  answered: "Answered", unsure: "Not sure", refused: "Declined", clarify: "Asked back", report_limit: "Could not see",
  action_proposed: "Asked for approval", step_limit: "Step limit", budget: "Budget reached", error: "Error",
};

/** Who did a step, coloured by kind: a model role, a tool call, a check in code, or the owner. */
const BY: Record<AgentRunStep["by"], { label: string; chip: string; dot: string }> = {
  llm: { label: "model", chip: "bg-violet-50 text-violet-800 ring-violet-200", dot: "from-violet-500 to-fuchsia-500" },
  tool: { label: "tool", chip: "bg-indigo-50 text-indigo-800 ring-indigo-200", dot: "from-indigo-500 to-teal-500" },
  code: { label: "code", chip: "bg-slate-100 text-slate-700 ring-slate-200", dot: "from-slate-400 to-slate-500" },
  owner: { label: "owner", chip: "bg-emerald-50 text-emerald-800 ring-emerald-200", dot: "from-emerald-500 to-teal-500" },
};

function ago(iso: string, now: number): string {
  const s = Math.max(0, Math.round((now - Date.parse(iso)) / 1000));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(iso).toLocaleString();
}

function seconds(run: AgentRunRecord, now: number): string {
  const end = run.finishedAt ? Date.parse(run.finishedAt) : now;
  return `${((end - Date.parse(run.startedAt)) / 1000).toFixed(1)} s`;
}

/**
 * The record of every message: each question (from the dashboard chat, WhatsApp or an incident), the parts of the agent that
 * worked on it, every tool it called with its arguments and result, the answer, and what it cost. A run that is still
 * working updates every few seconds, step by step.
 */
export function AgentRunsView() {
  const runs = useAgentRuns();
  const now = useNow(1000);
  const [chosen, setChosen] = useState<string | null>(null);
  const [channel, setChannel] = useState<"all" | AgentRunRecord["channel"]>("all");
  const [query, setQuery] = useState("");

  const list = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (runs.data ?? []).filter(
      (r) => (channel === "all" || r.channel === channel) && (!q || r.input.toLowerCase().includes(q) || r.steps.some((s) => s.tool?.toLowerCase().includes(q))),
    );
  }, [runs.data, channel, query]);
  // A run that is no longer listed (for example after a new one arrived) falls back to the newest.
  const selected = list.find((r) => r.id === chosen) ?? list[0] ?? null;
  const running = (runs.data ?? []).filter((r) => r.status === "running").length;

  return (
    <>
      <PageHeader
        title="Agent runs"
        subtitle="Every message you sent, and everything the agent did for it: each part of the agent, each tool, the answer and the cost. Live."
        action={
          <span className={`inline-flex items-center gap-2 rounded-full px-3 py-1.5 text-[13px] font-bold ${running ? "bg-indigo-600 text-white shadow-[0_8px_20px_-8px_rgba(79,70,229,0.8)]" : "bg-white text-slate-600 ring-1 ring-edge"}`}>
            {running ? <StateIcon state="running" size={14} /> : null}
            {running ? `${running} working now` : "Nothing running"}
          </span>
        }
      />

      <div className="rise mb-4 flex flex-wrap items-center gap-2">
        <div role="tablist" aria-label="Where the message came from" className="flex gap-1 rounded-2xl bg-white/80 p-1 shadow-sm ring-1 ring-edge">
          {(["all", "web", "whatsapp", "incident"] as const).map((c) => (
            <button
              key={c}
              type="button"
              role="tab"
              aria-selected={channel === c}
              onClick={() => setChannel(c)}
              className={`rounded-xl px-3 py-1.5 text-xs font-semibold transition ${channel === c ? "bg-indigo-600 text-white shadow" : "text-slate-600 hover:bg-indigo-50 hover:text-indigo-700"}`}
            >
              {c === "all" ? "All" : CHANNEL[c].label}
            </button>
          ))}
        </div>
        <label className="sr-only" htmlFor="run-search">Search the messages and tools</label>
        <input
          id="run-search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search a message or a tool..."
          className="min-w-0 flex-1 rounded-xl border border-slate-400 bg-white px-3 py-2 text-sm shadow-sm transition outline-none focus:border-indigo-500 focus:ring-4 focus:ring-indigo-100 sm:max-w-xs"
        />
      </div>

      {runs.isPending && <Loading label="Loading the agent's work..." />}
      {runs.isError && !runs.data && <LoadError onRetry={() => runs.refetch()} />}
      {runs.isSuccess && list.length === 0 && <Empty>No messages yet. Ask something in the chat or on WhatsApp, and every step the agent takes will show up here.</Empty>}

      {list.length > 0 && (
        <div className="grid items-start gap-4 lg:grid-cols-[minmax(260px,360px)_1fr]">
          <ul aria-label="Messages" className="space-y-2 lg:max-h-[calc(100vh-14rem)] lg:overflow-y-auto lg:pr-1">
            {list.map((run, i) => {
              const active = selected?.id === run.id;
              return (
                <li key={run.id} className="rise" style={{ animationDelay: `${Math.min(i, 10) * 40}ms` }}>
                  <button
                    type="button"
                    onClick={() => setChosen(run.id)}
                    aria-current={active ? "true" : undefined}
                    className={`w-full rounded-2xl border p-3 text-left transition duration-200 ${
                      active ? "border-indigo-300 bg-white shadow-[0_12px_28px_-14px_rgba(79,70,229,0.7)]" : "border-edge bg-white/70 hover:-translate-y-0.5 hover:bg-white hover:shadow-md"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <Badge tone={CHANNEL[run.channel].tone}>{CHANNEL[run.channel].label}</Badge>
                      <span className="flex items-center gap-1.5 text-[11px] text-dim">
                        <StateIcon state={run.status === "running" ? "running" : run.status === "failed" ? "failed" : "done"} size={14} />
                        {ago(run.startedAt, now)}
                      </span>
                    </div>
                    <p className="mt-2 line-clamp-2 text-sm font-semibold">{run.input}</p>
                    <p className="mt-1 flex flex-wrap gap-1">
                      {[...new Set(run.steps.filter((s) => s.tool).map((s) => s.tool))].slice(0, 4).map((tool) => (
                        <code key={tool} className="rounded-md bg-indigo-50 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-indigo-700">{tool}</code>
                      ))}
                      <span className="text-[11px] text-dim">
                        {run.steps.length} step{run.steps.length === 1 ? "" : "s"}
                        {run.outcome ? ` · ${OUTCOME[run.outcome] ?? run.outcome}` : ""}
                      </span>
                    </p>
                  </button>
                </li>
              );
            })}
          </ul>

          {selected && <RunDetail key={selected.id} run={selected} now={now} />}
        </div>
      )}
    </>
  );
}

function RunDetail({ run, now }: { run: AgentRunRecord; now: number }) {
  const longest = Math.max(1, ...run.steps.map((s) => s.durationMs ?? 0));
  const used = new Set(run.steps.map((s) => s.type));
  const last = run.steps.at(-1);
  const working = run.status === "running";
  const tools = run.steps.filter((s) => s.type === "tool");
  const roles = [...new Set(run.steps.map((s) => s.agent))];

  return (
    <article className="panel rise space-y-5 rounded-3xl p-5 lg:sticky lg:top-24" aria-label="What the agent did">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-center gap-3">
          <WatchDogLoader size={44} calm={!working} />
          <div>
            <p className="flex flex-wrap items-center gap-2 text-xs text-dim">
              <Badge tone={CHANNEL[run.channel].tone}>{CHANNEL[run.channel].label}</Badge>
              {run.site && <span className="font-semibold text-slate-700">{run.site}</span>}
              <span>{new Date(run.startedAt).toLocaleString()}</span>
            </p>
            <p className="mt-1 text-sm font-bold">
              {working ? "Working on it" : run.status === "failed" ? "The run failed" : OUTCOME[run.outcome ?? ""] ?? "Finished"} · {seconds(run, now)}
            </p>
          </div>
        </div>
        <StateIcon state={working ? "running" : run.status === "failed" ? "failed" : "done"} size={26} />
      </header>

      {working && (
        <div className="h-1.5 overflow-hidden rounded-full bg-indigo-100" aria-hidden>
          <div className="indeterminate h-full w-2/5 rounded-full bg-gradient-to-r from-indigo-500 to-teal-400" />
        </div>
      )}

      <div className="flex justify-end">
        <p className="max-w-[90%] rounded-2xl rounded-br-md bg-gradient-to-br from-indigo-600 to-indigo-500 px-4 py-2 text-sm text-white shadow-[0_8px_18px_-8px_rgba(79,70,229,0.7)]">{run.input}</p>
      </div>

      {/* The pipeline: which parts of the agent worked on this message, and which one is working now. */}
      <section aria-label="The parts of the agent">
        <h3 className="mb-2 text-[11px] font-bold tracking-wider text-dim uppercase">The agent&apos;s pipeline</h3>
        <ol className="flex flex-wrap items-center gap-1.5">
          {PIPELINE.map((type, i) => {
            const role = STEP_ROLES[type];
            const on = used.has(type);
            const now_ = working && last?.type === type;
            const count = run.steps.filter((s) => s.type === type).length;
            return (
              <li key={type} className="flex items-center gap-1.5">
                <span
                  title={role.what}
                  className={`relative inline-flex items-center gap-1.5 rounded-xl px-2.5 py-1.5 text-[11px] font-bold ring-1 transition ${
                    now_ ? "bg-indigo-600 text-white ring-indigo-600 shadow-[0_8px_18px_-8px_rgba(79,70,229,0.9)]" : on ? BY[role.by].chip : "bg-white text-slate-400 ring-slate-200"
                  }`}
                >
                  {now_ && <span className="ping-ring absolute inset-0 rounded-xl bg-indigo-400" aria-hidden />}
                  <span className="relative">{role.agent}</span>
                  {count > 1 && <span className="relative rounded-full bg-white/70 px-1 text-[10px] text-indigo-800">x{count}</span>}
                </span>
                {i < PIPELINE.length - 1 && (
                  <svg aria-hidden viewBox="0 0 24 8" className="h-2 w-5">
                    <path d="M0 4h20" stroke={on ? "#6366f1" : "#cbd5e1"} strokeWidth="2" strokeDasharray="3 3" className={working ? "ekg" : ""} />
                    <path d="M18 1l4 3-4 3" fill="none" stroke={on ? "#6366f1" : "#cbd5e1"} strokeWidth="1.6" />
                  </svg>
                )}
              </li>
            );
          })}
        </ol>
      </section>

      {/* Every step, in order: who did it, the tool and its arguments, the result and how long it took. */}
      <section aria-label="Every step">
        <h3 className="mb-2 text-[11px] font-bold tracking-wider text-dim uppercase">Every step ({run.steps.length})</h3>
        {run.steps.length === 0 ? (
          <p className="text-sm text-dim">No step recorded yet.</p>
        ) : (
          <ol className="relative space-y-3 border-l-2 border-indigo-100 pl-5">
            {run.steps.map((step) => {
              const isNow = working && step === last;
              const by = BY[step.by];
              return (
                <li key={step.index} className="slide-in relative">
                  <span aria-hidden className={`absolute top-3 -left-[29px] grid size-4 place-items-center rounded-full bg-gradient-to-br ring-4 ring-white ${by.dot}`}>
                    {isNow && <span className="ping-ring absolute inset-0 rounded-full bg-indigo-400" />}
                  </span>
                  <div className={`rounded-2xl border p-3 ${isNow ? "border-indigo-300 bg-indigo-50/60" : "border-edge bg-white/80"}`}>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-[11px] font-bold text-dim">#{step.index}</span>
                      <span className={`rounded-lg px-2 py-0.5 text-[11px] font-bold ring-1 ${by.chip}`}>
                        {step.agent} <span className="font-medium opacity-70">· {by.label}</span>
                      </span>
                      {step.tool && <code className="rounded-md bg-indigo-600 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-white">{step.tool}</code>}
                      <span className="ml-auto flex items-center gap-1.5 text-[11px] text-dim">
                        {isNow ? <StateIcon state="running" size={13} /> : null}
                        {step.durationMs !== null ? `${step.durationMs} ms` : ""}
                      </span>
                    </div>
                    <p className="mt-1.5 text-sm text-slate-800">{step.summary || <span className="text-dim">no result text</span>}</p>
                    {step.durationMs !== null && (
                      <div className="mt-2 h-1 overflow-hidden rounded-full bg-slate-100" aria-hidden>
                        <div className={`h-full rounded-full bg-gradient-to-r ${by.dot} transition-[width] duration-700`} style={{ width: `${Math.max(3, (step.durationMs / longest) * 100)}%` }} />
                      </div>
                    )}
                    {step.args && Object.keys(step.args).length > 0 && (
                      <details className="mt-2 text-xs">
                        <summary className="cursor-pointer font-semibold text-indigo-700 hover:underline">Arguments the tool was called with</summary>
                        <pre className="mt-1.5 overflow-x-auto rounded-xl bg-slate-900 p-3 font-mono text-[11px] leading-relaxed text-slate-100">{JSON.stringify(step.args, null, 2)}</pre>
                      </details>
                    )}
                  </div>
                </li>
              );
            })}
          </ol>
        )}
      </section>

      {(run.reply || run.error) && (
        <section aria-label="The answer">
          <h3 className="mb-2 text-[11px] font-bold tracking-wider text-dim uppercase">{run.error ? "What went wrong" : "The answer that was sent"}</h3>
          <p className={`rounded-2xl rounded-bl-md border p-4 text-sm whitespace-pre-line ${run.error ? "border-red-200 bg-red-50 text-red-800" : "border-edge bg-slate-50"}`}>{run.error ?? run.reply}</p>
        </section>
      )}

      <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {[
          ["Tool calls", String(tools.length)],
          ["Parts used", String(roles.length)],
          ["Tokens", `${run.promptTokens.toLocaleString()} in / ${run.completionTokens.toLocaleString()} out`],
          ["Cost", `$${run.costUsd.toFixed(4)}`],
        ].map(([label, value]) => (
          <div key={label} className="rounded-2xl bg-gradient-to-br from-indigo-50 to-teal-50 p-3 ring-1 ring-edge">
            <dt className="text-[10px] font-bold tracking-wider text-dim uppercase">{label}</dt>
            <dd className="mt-0.5 font-mono text-[13px] font-bold">{value}</dd>
          </div>
        ))}
      </dl>
    </article>
  );
}
