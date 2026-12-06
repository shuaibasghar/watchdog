"use client";

import { useMemo, useState } from "react";
import {
  Activity, BadgeCheck, Bot, CheckCircle2, ChevronDown, CircleDollarSign, Clock3, Hourglass, ListOrdered, MessageCircle, MessageSquareText, MonitorSmartphone,
  PenLine, Play, Scale, Search, Server, ShieldCheck, Siren, Tags, Terminal, UserCheck, Workflow, XCircle, type LucideIcon,
} from "lucide-react";
import { PageHeader, StatCard } from "@/components/ui/card";
import { WatchDogLoader } from "@/components/ui/loader";
import { Empty, LoadError, Loading } from "@/components/ui/query-state";
import { Tilt } from "@/components/ui/tilt";
import { nextStepAfter, roleOf } from "@/lib/agent-roles";
import { PROVIDER_LABEL, compactNumber, formatUsd } from "@/lib/ai-usage";
import { describeAction } from "@/lib/format";
import { useNow } from "@/lib/use-now";
import type { AgentRunRecord, AgentRunStep, RunAction } from "@/types/dashboard";
import { useAgentRuns } from "./hooks";
import { StateIcon } from "./live-ops";

// ---- words, colours and icons --------------------------------------------------------------------------------------------

const CHANNEL: Record<AgentRunRecord["channel"], { label: string; icon: LucideIcon; chip: string }> = {
  web: { label: "Dashboard chat", icon: MonitorSmartphone, chip: "bg-indigo-50 text-indigo-800 ring-indigo-200" },
  whatsapp: { label: "WhatsApp", icon: MessageCircle, chip: "bg-emerald-50 text-emerald-800 ring-emerald-200" },
  incident: { label: "Incident", icon: Siren, chip: "bg-amber-50 text-amber-900 ring-amber-200" },
};

const OUTCOME: Record<string, string> = {
  answered: "Answered", unsure: "Not sure", refused: "Declined", clarify: "Asked back", report_limit: "Could not see",
  action_proposed: "Asked for approval", step_limit: "Step limit", budget: "Budget reached", error: "Error",
};

/** Who did a step: a model, a tool, a check in code, or the owner. Colour AND a word, never colour alone. */
const BY: Record<AgentRunStep["by"], { label: string; chip: string; bar: string; side: string; face: string }> = {
  llm: { label: "AI model", chip: "bg-violet-50 text-violet-800 ring-violet-200", bar: "from-violet-500 to-fuchsia-500", side: "#6d28d9", face: "from-violet-500 to-fuchsia-500" },
  tool: { label: "tool", chip: "bg-indigo-50 text-indigo-800 ring-indigo-200", bar: "from-indigo-500 to-sky-500", side: "#3730a3", face: "from-indigo-500 to-sky-500" },
  code: { label: "code", chip: "bg-slate-100 text-slate-700 ring-slate-300", bar: "from-slate-400 to-slate-600", side: "#334155", face: "from-slate-500 to-slate-700" },
  owner: { label: "you", chip: "bg-emerald-50 text-emerald-800 ring-emerald-200", bar: "from-emerald-500 to-teal-500", side: "#047857", face: "from-emerald-500 to-teal-500" },
};

/** The parts of the agent, in order, and the two parts of an action after the answer. */
const NODES: { type: string; agent: string; by: AgentRunStep["by"]; icon: LucideIcon; what: string }[] = [
  { type: "intent", agent: "Classifier", by: "llm", icon: Tags, what: "Sorts the message: status, diagnose, action, explain or refuse." },
  { type: "tool", agent: "Investigator", by: "tool", icon: Search, what: "Calls tools on your server to collect evidence." },
  { type: "rank", agent: "Ranker", by: "llm", icon: ListOrdered, what: "Ranks the possible causes from the evidence." },
  { type: "gate", agent: "Confidence gate", by: "code", icon: ShieldCheck, what: "Decides if the evidence is strong enough to name a cause." },
  { type: "policy", agent: "Policy check", by: "code", icon: Scale, what: "Decides if an action may be asked for." },
  { type: "critic", agent: "Critic", by: "llm", icon: BadgeCheck, what: "Checks the draft answer against the facts." },
  { type: "reply", agent: "Reply writer", by: "llm", icon: PenLine, what: "Writes the answer in your language." },
  { type: "approval", agent: "Your approval", by: "owner", icon: UserCheck, what: "You approve or reject the request." },
  { type: "verify", agent: "Collector", by: "code", icon: Server, what: "Runs the approved action on the server and reports back." },
];
const ICON_OF: Record<string, LucideIcon> = Object.fromEntries(NODES.map((n) => [n.type, n.icon]));

function ago(iso: string, now: number): string {
  const s = Math.max(0, Math.round((now - Date.parse(iso)) / 1000));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(iso).toLocaleDateString();
}

function secs(ms: number): string {
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}

const isCommandRun = (run: AgentRunRecord) => run.steps.length > 0 && run.steps.every((s) => s.tool?.startsWith("owner_command:"));
const waitingAction = (run: AgentRunRecord) => run.actions.find((a) => a.status === "pending_approval");
const busyAction = (run: AgentRunRecord) => run.actions.find((a) => a.status === "approved" || a.status === "running");

/** Where a message is now, in one word and one state, counting the action it asked for (not only the answer). */
function phase(run: AgentRunRecord): { label: string; state: "running" | "waiting" | "done" | "failed" } {
  if (run.status === "running") return { label: "Agent working", state: "running" };
  if (run.status === "failed") return { label: "Failed", state: "failed" };
  if (waitingAction(run)) return { label: "Waiting for your approval", state: "waiting" };
  if (busyAction(run)) return { label: "Action running on the server", state: "running" };
  if (run.actions.some((a) => a.status === "failed")) return { label: "Action failed", state: "failed" };
  if (run.actions.some((a) => a.status === "succeeded")) return { label: "Action done", state: "done" };
  if (isCommandRun(run)) return { label: "Command handled", state: "done" };
  return { label: OUTCOME[run.outcome ?? ""] ?? "Finished", state: "done" };
}

const EDGE: Record<ReturnType<typeof phase>["state"], string> = {
  running: "before:bg-gradient-to-b before:from-indigo-500 before:to-sky-400",
  waiting: "before:bg-gradient-to-b before:from-amber-400 before:to-orange-500",
  done: "before:bg-gradient-to-b before:from-emerald-400 before:to-teal-500",
  failed: "before:bg-gradient-to-b before:from-red-500 before:to-rose-500",
};

// ---- the page ------------------------------------------------------------------------------------------------------------

/**
 * The record of every message (dashboard chat, WhatsApp, incident, and typed commands such as "approve CODE"): the parts of the
 * agent that worked on it in a 3D pipeline, every step as a trace on a timeline (who did it, the tool, its arguments, the result,
 * how long), the action it asked for from request to result, the answer and the cost. Live: new steps arrive as they happen.
 */
export function AgentRunsView() {
  const runs = useAgentRuns();
  const now = useNow(1000);
  const [chosen, setChosen] = useState<string | null>(null);
  const [channel, setChannel] = useState<"all" | AgentRunRecord["channel"]>("all");
  const [query, setQuery] = useState("");

  const all = useMemo(() => runs.data ?? [], [runs.data]);
  const list = useMemo(() => {
    const q = query.trim().toLowerCase();
    return all.filter((r) => (channel === "all" || r.channel === channel) && (!q || r.input.toLowerCase().includes(q) || r.steps.some((s) => s.tool?.toLowerCase().includes(q))));
  }, [all, channel, query]);
  const selected = list.find((r) => r.id === chosen) ?? list[0] ?? null;

  const working = all.filter((r) => r.status === "running").length;
  const waiting = all.filter((r) => waitingAction(r)).length;
  const actionsDone = all.reduce((n, r) => n + r.actions.filter((a) => a.status === "succeeded").length, 0);
  const finished = all.filter((r) => r.finishedAt);
  const avg = finished.length ? finished.reduce((n, r) => n + (Date.parse(r.finishedAt!) - Date.parse(r.startedAt)), 0) / finished.length : 0;

  return (
    <>
      <PageHeader
        title="Agent runs"
        subtitle="Every message and what happened to it: which part of the agent worked, every tool it called, the action it asked for, and the answer. Live."
        action={
          <span className={`inline-flex items-center gap-2 rounded-full px-3.5 py-2 text-[13px] font-bold ${working ? "bg-indigo-600 text-white shadow-[0_8px_20px_-8px_rgba(79,70,229,0.8)]" : "bg-white text-slate-600 ring-1 ring-edge"}`}>
            <span className="relative inline-flex size-2.5">
              <span className={`ping-ring absolute inset-0 rounded-full ${working ? "bg-white" : "bg-emerald-500"}`} />
              <span className={`relative size-2.5 rounded-full ${working ? "bg-white" : "bg-emerald-500"}`} />
            </span>
            {working ? `${working} working now` : "Live · nothing running"}
          </span>
        }
      />

      <div className="mb-5 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatCard icon={MessageSquareText} label="Messages" value={String(all.length)} hint="the latest 40" />
        <StatCard icon={Activity} label="Working now" value={String(working)} hint={working ? "watch the trace grow" : "all answered"} />
        <StatCard icon={Hourglass} label="Waiting for you" value={String(waiting)} hint={waiting ? "approve or reject" : "nothing to approve"} />
        <StatCard icon={Clock3} label="Average answer" value={avg ? secs(avg) : "-"} hint={`${actionsDone} action${actionsDone === 1 ? "" : "s"} done`} />
      </div>

      <div className="rise mb-4 flex flex-wrap items-center gap-2">
        <div role="tablist" aria-label="Where the message came from" className="flex flex-wrap gap-1 rounded-2xl bg-white p-1 shadow-sm ring-1 ring-edge">
          {(["all", "web", "whatsapp", "incident"] as const).map((c) => (
            <button
              key={c}
              type="button"
              role="tab"
              aria-selected={channel === c}
              onClick={() => setChannel(c)}
              className={`min-h-9 rounded-xl px-3 text-[13px] font-semibold transition ${channel === c ? "bg-gradient-to-r from-indigo-600 to-indigo-500 text-white shadow" : "text-slate-600 hover:bg-indigo-50 hover:text-indigo-700"}`}
            >
              {c === "all" ? `All (${all.length})` : CHANNEL[c].label}
            </button>
          ))}
        </div>
        <label className="relative min-w-0 flex-1 sm:max-w-xs">
          <span className="sr-only">Search the messages and tools</span>
          <Search aria-hidden className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-slate-400" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search a message or a tool..."
            className="h-11 w-full rounded-xl border border-slate-300 bg-white pr-3 pl-9 text-sm shadow-sm transition outline-none focus:border-indigo-500 focus:ring-4 focus:ring-indigo-100"
          />
        </label>
      </div>

      {runs.isPending && <Loading label="Loading the agent's work..." />}
      {runs.isError && !runs.data && <LoadError onRetry={() => runs.refetch()} />}
      {runs.isSuccess && list.length === 0 && <Empty>No messages yet. Ask something in the chat or on WhatsApp, and every step shows up here as it happens.</Empty>}

      {list.length > 0 && (
        <div className="grid items-start gap-5 xl:grid-cols-[340px_minmax(0,1fr)]">
          <section aria-label="Messages" className="panel overflow-hidden rounded-3xl xl:sticky xl:top-20">
            <h2 className="flex items-center justify-between border-b border-edge px-4 py-3 text-sm font-bold">
              Messages <span className="text-xs font-semibold text-dim">newest first</span>
            </h2>
            <ul className="scroll-soft max-h-[420px] space-y-2 overflow-y-auto p-3 xl:max-h-[calc(100dvh-13rem)]">
              {list.map((run, i) => (
                <li key={run.id} className="rise" style={{ animationDelay: `${Math.min(i, 10) * 35}ms` }}>
                  <MessageItem run={run} now={now} active={selected?.id === run.id} onPick={() => setChosen(run.id)} />
                </li>
              ))}
            </ul>
          </section>

          {selected && <RunDetail key={selected.id} run={selected} now={now} />}
        </div>
      )}
    </>
  );
}

function MessageItem({ run, now, active, onPick }: { run: AgentRunRecord; now: number; active: boolean; onPick: () => void }) {
  const p = phase(run);
  const ch = CHANNEL[run.channel];
  const used = new Set(run.steps.map((s) => s.type));
  return (
    <button
      type="button"
      onClick={onPick}
      aria-current={active ? "true" : undefined}
      className={`relative w-full overflow-hidden rounded-2xl border p-3 pl-4 text-left transition duration-200 before:absolute before:inset-y-0 before:left-0 before:w-1.5 ${EDGE[p.state]} ${
        active ? "border-indigo-300 bg-white shadow-[0_14px_30px_-14px_rgba(79,70,229,0.7)] ring-2 ring-indigo-200" : "border-edge bg-white/80 hover:-translate-y-0.5 hover:bg-white hover:shadow-md"
      }`}
    >
      <div className="flex items-center justify-between gap-2">
        <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-bold ring-1 ${ch.chip}`}>
          <ch.icon aria-hidden className="size-3.5" />
          {ch.label}
        </span>
        <span className="flex items-center gap-1.5 text-xs text-dim">
          <StateIcon state={p.state} size={14} />
          {ago(run.startedAt, now)}
        </span>
      </div>
      <p className="mt-2 line-clamp-2 text-sm font-semibold text-slate-900">{run.input}</p>
      <div className="mt-2 flex items-center justify-between gap-2">
        {/* The parts used, as a row of dots in pipeline order. */}
        <span className="flex items-center gap-1" aria-label={`${used.size} parts of the agent worked on it`}>
          {NODES.filter((n) => used.has(n.type) || (n.type === "approval" && run.actions.length) || (n.type === "verify" && run.actions.some((a) => a.startedAt))).map((n) => (
            <span key={n.type} title={n.agent} className={`size-2 rounded-full bg-gradient-to-br ${BY[n.by].bar}`} />
          ))}
        </span>
        <span className={`truncate text-xs font-semibold ${p.state === "waiting" ? "text-amber-700" : p.state === "failed" ? "text-red-700" : p.state === "running" ? "text-indigo-700" : "text-emerald-700"}`}>{p.label}</span>
      </div>
    </button>
  );
}

// ---- one message in detail -----------------------------------------------------------------------------------------------

function Section({ n, icon: Icon, title, note, children, right }: { n: number; icon: LucideIcon; title: string; note?: string; children: React.ReactNode; right?: React.ReactNode }) {
  return (
    <section className="panel card3d rise rounded-3xl p-4 sm:p-5" aria-labelledby={`sec-${n}`}>
      <header className="mb-4 flex flex-wrap items-center gap-3">
        <span className="block3d grid size-10 shrink-0 place-items-center rounded-xl bg-gradient-to-br from-indigo-500 to-teal-500 text-white" style={{ "--side": "#312e81" } as React.CSSProperties}>
          <Icon aria-hidden className="size-5" />
        </span>
        <div className="min-w-0 flex-1">
          <h3 id={`sec-${n}`} className="text-base font-extrabold tracking-tight">
            <span className="mr-1.5 text-indigo-600">{n}.</span>
            {title}
          </h3>
          {note && <p className="text-[13px] text-dim">{note}</p>}
        </div>
        {right}
      </header>
      {children}
    </section>
  );
}

function RunDetail({ run, now }: { run: AgentRunRecord; now: number }) {
  const p = phase(run);
  const working = run.status === "running";
  const ch = CHANNEL[run.channel];
  const end = run.finishedAt ? Date.parse(run.finishedAt) : now;
  const tools = run.steps.filter((s) => s.type === "tool");
  let n = 0;

  return (
    <div className="min-w-0 space-y-4" aria-live="polite">
      {/* 1. The message and where it is now */}
      <Tilt max={3} className="panel rise relative overflow-hidden rounded-3xl p-5">
        <div aria-hidden className="absolute inset-0 bg-gradient-to-br from-indigo-50 via-white to-teal-50" />
        <div className="relative">
          <div className="flex flex-wrap items-center gap-4">
            <span className="pop shrink-0">
              <WatchDogLoader size={64} calm={!working} />
            </span>
            <div className="min-w-0 flex-1">
              <p className="flex flex-wrap items-center gap-2 text-xs text-dim">
                <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 font-bold ring-1 ${ch.chip}`}>
                  <ch.icon aria-hidden className="size-3.5" />
                  {ch.label}
                </span>
                {run.site && <span className="font-semibold text-slate-700">{run.site}</span>}
                <span>{new Date(run.startedAt).toLocaleString()}</span>
              </p>
              <p className="mt-1 flex items-center gap-2 text-xl font-extrabold tracking-tight sm:text-2xl">
                <StateIcon state={p.state} size={24} />
                {p.label}
              </p>
              <p className="text-[13px] text-dim">
                {run.steps.length} step{run.steps.length === 1 ? "" : "s"} · {tools.length} tool call{tools.length === 1 ? "" : "s"} · {secs(end - Date.parse(run.startedAt))}
                {working ? " so far" : ""}
              </p>
            </div>
          </div>
          {(working || p.state === "waiting") && (
            <div className="mt-4 h-1.5 overflow-hidden rounded-full bg-indigo-100" aria-hidden>
              <div className={`indeterminate h-full w-2/5 rounded-full bg-gradient-to-r ${p.state === "waiting" ? "from-amber-400 to-orange-500" : "from-indigo-500 to-teal-400"}`} />
            </div>
          )}
          <div className="mt-4 flex justify-end">
            <p className="max-w-[92%] rounded-2xl rounded-br-md bg-gradient-to-br from-indigo-600 to-indigo-500 px-4 py-2.5 text-[15px] text-white shadow-[0_10px_22px_-10px_rgba(79,70,229,0.8)]">{run.input}</p>
          </div>
        </div>
      </Tilt>

      <Section n={++n} icon={Workflow} title="Who worked on it" note="Each block is one part of WatchDog. The lit one is working now; grey ones were not needed.">
        <Pipeline run={run} />
      </Section>

      <Section
        n={++n}
        icon={Activity}
        title="Trace"
        note="Every step on a timeline: when it started, how long it took and what it found. Open a step for the details."
        right={<Legend />}
      >
        <Trace run={run} now={now} />
      </Section>

      {run.actions.length > 0 && (
        <Section n={++n} icon={Play} title="The action it asked for" note="From the request to the result on your server. Nothing runs before you approve.">
          <div className="space-y-4">
            {run.actions.map((a) => (
              <ActionJourney key={a.id} action={a} now={now} />
            ))}
          </div>
        </Section>
      )}

      {(run.reply || run.error) && (
        <Section n={++n} icon={run.error ? XCircle : MessageSquareText} title={run.error ? "What went wrong" : "The answer that was sent"}>
          <p className={`rounded-2xl rounded-bl-md border p-4 text-[15px] leading-relaxed whitespace-pre-line ${run.error ? "border-red-200 bg-red-50 text-red-800" : "border-edge bg-slate-50 text-slate-800"}`}>{run.error ?? run.reply}</p>
        </Section>
      )}

      <Section n={++n} icon={CircleDollarSign} title="Model and cost">
        <dl className="grid grid-cols-2 gap-3 md:grid-cols-4">
          {[
            { label: "AI model", value: run.model ? run.model : isCommandRun(run) ? "none (handled in code)" : "not recorded", sub: run.provider ? PROVIDER_LABEL[run.provider] : "" },
            { label: "Tokens in", value: compactNumber(run.promptTokens), sub: `${run.promptTokens.toLocaleString()} sent to the model` },
            { label: "Tokens out", value: compactNumber(run.completionTokens), sub: `${run.completionTokens.toLocaleString()} written by it` },
            { label: "Cost", value: run.costUsd ? formatUsd(run.costUsd) : "-", sub: run.costUsd ? "estimate" : "no price for this model" },
          ].map((s) => (
            <div key={s.label} className="rounded-2xl bg-gradient-to-br from-indigo-50 to-teal-50 p-3.5 ring-1 ring-edge">
              <dt className="text-xs font-bold tracking-wide text-slate-600 uppercase">{s.label}</dt>
              <dd className="mt-1 font-mono text-[15px] font-bold break-words">{s.value}</dd>
              {s.sub && <dd className="text-xs text-dim">{s.sub}</dd>}
            </div>
          ))}
        </dl>
      </Section>
    </div>
  );
}

function Legend() {
  return (
    <ul className="flex flex-wrap gap-1.5" aria-label="Colours of the steps">
      {(Object.keys(BY) as AgentRunStep["by"][]).map((k) => (
        <li key={k} className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-bold ring-1 ${BY[k].chip}`}>
          <span className={`size-2 rounded-full bg-gradient-to-br ${BY[k].bar}`} aria-hidden />
          {BY[k].label}
        </li>
      ))}
    </ul>
  );
}

// ---- 2. the pipeline, as 3D blocks ---------------------------------------------------------------------------------------

function Pipeline({ run }: { run: AgentRunRecord }) {
  const counts = new Map<string, number>();
  for (const s of run.steps) counts.set(s.type, (counts.get(s.type) ?? 0) + 1);
  const working = run.status === "running";
  const pendingAction = waitingAction(run);
  const runningAction = busyAction(run);
  const actionEnded = run.actions.find((a) => a.status === "succeeded" || a.status === "failed");

  // A typed command has its own two-block pipeline.
  const nodes = isCommandRun(run)
    ? [
        { type: "reply", agent: "Command handler", by: "code" as const, icon: Terminal, what: "A typed command, answered in code without an AI model." },
        ...(run.steps.some((s) => s.type === "approval") ? [NODES[7]] : []),
        ...(run.actions.length ? [NODES[8]] : []),
      ]
    : NODES.filter((n) => (n.type !== "approval" && n.type !== "verify") || run.actions.length > 0);

  const active = working ? nextStepAfter(run.steps.at(-1)?.type) : pendingAction ? "approval" : runningAction ? "verify" : null;

  return (
    <ol className="flex flex-wrap items-center gap-x-1 gap-y-5 pt-2 pb-1">
      {nodes.map((node, i) => {
        const used = counts.has(node.type) || (node.type === "approval" && run.actions.some((a) => a.decidedAt)) || (node.type === "verify" && !!actionEnded);
        const isNow = active === node.type;
        const failed = node.type === "verify" && actionEnded?.status === "failed" && !isNow;
        const style = BY[node.by];
        const count = counts.get(node.type) ?? 0;
        return (
          <li key={node.type + i} className="flex items-center gap-1">
            <div className="flex flex-col items-center gap-1.5" title={node.what}>
              <span
                className={`block3d relative grid size-14 place-items-center rounded-2xl text-white ${isNow ? "block3d-on" : ""} ${
                  used || isNow ? `bg-gradient-to-br ${style.face}` : "bg-slate-200 text-slate-400"
                } ${failed ? "from-red-500! to-rose-600!" : ""}`}
                style={{ "--side": used || isNow ? (failed ? "#991b1b" : style.side) : "#94a3b8" } as React.CSSProperties}
              >
                {isNow && <span aria-hidden className={`ping-ring absolute inset-0 rounded-2xl ${node.type === "approval" ? "bg-amber-400" : "bg-indigo-400"}`} />}
                <node.icon aria-hidden className={`relative size-6 ${isNow && node.type !== "approval" ? "animate-pulse" : ""}`} strokeWidth={2.2} />
                {count > 1 && <span className="absolute -top-2 -right-2 grid min-w-5 place-items-center rounded-full bg-white px-1 text-[11px] font-extrabold text-indigo-700 shadow ring-1 ring-indigo-200">x{count}</span>}
                {used && !isNow && (
                  <span className="absolute -right-1.5 -bottom-1.5 grid size-5 place-items-center rounded-full bg-white shadow ring-1 ring-slate-200">
                    {failed ? <XCircle aria-hidden className="size-4 text-red-600" /> : <CheckCircle2 aria-hidden className="size-4 text-emerald-600" />}
                  </span>
                )}
              </span>
              <span className={`max-w-[84px] text-center text-[11px] leading-tight font-bold ${isNow ? "text-indigo-700" : used ? "text-slate-800" : "text-slate-400"}`}>
                {node.agent}
                <span className="block font-medium text-dim">{isNow ? (node.type === "approval" ? "waiting for you" : "working now") : used ? style.label : "not needed"}</span>
              </span>
            </div>
            {i < nodes.length - 1 && (
              <svg aria-hidden viewBox="0 0 30 10" className="mb-9 h-2.5 w-6 shrink-0 sm:w-8">
                <path d="M0 5h25" stroke={used ? "#6366f1" : "#cbd5e1"} strokeWidth="2.4" strokeDasharray="4 4" className={isNow || (used && working) ? "flow" : ""} />
                <path d="M23 1.5l5 3.5-5 3.5" fill="none" stroke={used ? "#6366f1" : "#cbd5e1"} strokeWidth="2" strokeLinecap="round" />
              </svg>
            )}
          </li>
        );
      })}
    </ol>
  );
}

// ---- 3. the trace, as a waterfall -----------------------------------------------------------------------------------------

function Trace({ run, now }: { run: AgentRunRecord; now: number }) {
  const start = Date.parse(run.startedAt);
  const working = run.status === "running";
  const lastEnd = run.steps.length ? Math.max(...run.steps.map((s) => Date.parse(s.at))) : start;
  const end = Math.max(lastEnd, run.finishedAt ? Date.parse(run.finishedAt) : working ? now : lastEnd, start + 1);
  const span = end - start;
  const pct = (t: number) => Math.min(100, Math.max(0, ((t - start) / span) * 100));
  const next = working ? roleOf(nextStepAfter(run.steps.at(-1)?.type)) : null;

  if (run.steps.length === 0 && !working) return <p className="text-sm text-dim">No step was recorded for this message.</p>;

  return (
    <div>
      {/* The time scale */}
      <div className="mb-2 hidden grid-cols-[minmax(0,240px)_minmax(0,1fr)] gap-3 text-[11px] font-semibold text-dim md:grid" aria-hidden>
        <span>Step</span>
        <span className="flex justify-between">
          <span>0 s</span>
          <span>{secs(span / 2)}</span>
          <span>{secs(span)}</span>
        </span>
      </div>
      <ol className="space-y-2">
        {run.steps.map((step) => {
          const by = BY[step.by];
          const Icon = step.tool?.startsWith("owner_command:") ? Terminal : (ICON_OF[step.type] ?? Bot);
          const stepEnd = Date.parse(step.at);
          const stepStart = stepEnd - (step.durationMs ?? 0);
          const left = pct(stepStart);
          const width = Math.max(1.2, pct(stepEnd) - left);
          return (
            <li key={step.index} className="slide-in">
              <details className="group rounded-2xl border border-edge bg-white/90 transition open:shadow-md hover:border-indigo-200">
                <summary className="grid cursor-pointer list-none grid-cols-1 items-center gap-2 p-2.5 md:grid-cols-[minmax(0,240px)_minmax(0,1fr)] md:gap-3 [&::-webkit-details-marker]:hidden">
                  <span className="flex min-w-0 items-center gap-2">
                    <span className={`grid size-8 shrink-0 place-items-center rounded-lg bg-gradient-to-br text-white shadow ${by.bar}`}>
                      <Icon aria-hidden className="size-4" />
                    </span>
                    <span className="min-w-0">
                      <span className="block truncate text-[13px] font-bold">
                        <span className="mr-1 font-mono text-dim">#{step.index}</span>
                        {step.agent}
                      </span>
                      <span className="flex items-center gap-1">
                        <span className={`rounded px-1.5 text-[11px] font-bold ring-1 ${by.chip}`}>{by.label}</span>
                        {step.tool && <code className="truncate rounded bg-slate-900 px-1.5 font-mono text-[11px] text-white">{step.tool.replace("owner_command:", "")}</code>}
                      </span>
                    </span>
                    <ChevronDown aria-hidden className="ml-auto size-4 shrink-0 text-slate-400 transition group-open:rotate-180 md:hidden" />
                  </span>
                  <span className="flex items-center gap-2">
                    <span className="relative h-7 flex-1 rounded-lg bg-slate-100">
                      <span
                        className={`absolute inset-y-1 rounded-md bg-gradient-to-r shadow-sm ${by.bar}`}
                        style={{ left: `${left}%`, width: `${width}%` }}
                        title={`${secs(stepStart - start)} → ${secs(stepEnd - start)}`}
                      />
                    </span>
                    <span className="w-14 shrink-0 text-right font-mono text-xs font-bold text-slate-700">{step.durationMs !== null ? secs(step.durationMs) : "-"}</span>
                    <ChevronDown aria-hidden className="hidden size-4 shrink-0 text-slate-400 transition group-open:rotate-180 md:block" />
                  </span>
                  <span className="text-[13px] text-slate-700 md:col-span-2 md:pl-10">{step.summary || <span className="text-dim">no result text</span>}</span>
                </summary>
                <div className="space-y-2 border-t border-edge p-3 text-xs">
                  <p className="text-dim">
                    {roleOf(step.type, step.tool).what || "A step of the agent."} Started at {secs(stepStart - start)}, ended at {secs(stepEnd - start)} ({new Date(step.at).toLocaleTimeString()}).
                  </p>
                  {step.args && Object.keys(step.args).length > 0 ? (
                    <>
                      <p className="font-bold text-slate-700">Called with</p>
                      <pre className="scroll-soft overflow-x-auto rounded-xl bg-slate-950 p-3 font-mono text-[12px] leading-relaxed text-slate-100">{JSON.stringify(step.args, null, 2)}</pre>
                    </>
                  ) : (
                    <p className="text-dim">No arguments.</p>
                  )}
                </div>
              </details>
            </li>
          );
        })}

        {/* The part working now: steps are saved when they end, so this one has no row yet. */}
        {working && next && (
          <li className="rounded-2xl border-2 border-dashed border-indigo-300 bg-indigo-50/70 p-2.5">
            <div className="grid grid-cols-1 items-center gap-2 md:grid-cols-[minmax(0,240px)_minmax(0,1fr)] md:gap-3">
              <span className="flex items-center gap-2">
                <span className="grid size-8 place-items-center rounded-lg bg-indigo-600 text-white">
                  <StateIcon state="running" size={16} />
                </span>
                <span className="text-[13px] font-bold text-indigo-800">
                  Now: {next.agent}
                  <span className="block text-[11px] font-medium text-indigo-700">{next.what}</span>
                </span>
              </span>
              <span className="flex items-center gap-2">
                <span className="relative h-7 flex-1 rounded-lg bg-white">
                  <span className="bar-live absolute inset-y-1 rounded-md bg-gradient-to-r from-indigo-500 to-sky-400" style={{ left: `${pct(lastEnd)}%`, width: `${Math.max(2, 100 - pct(lastEnd))}%` }} />
                </span>
                <span className="w-14 shrink-0 text-right font-mono text-xs font-bold text-indigo-700">{secs(now - lastEnd)}</span>
                <span className="hidden size-4 md:block" />
              </span>
            </div>
          </li>
        )}
      </ol>
    </div>
  );
}

// ---- 4. an action from the request to the result -------------------------------------------------------------------------

function ActionJourney({ action, now }: { action: RunAction; now: number }) {
  const rejected = action.status === "rejected";
  const expired = action.status === "expired";
  const failed = action.status === "failed";
  const decidedWord = rejected ? "Rejected" : expired ? "Expired" : "Approved";
  type Stage = { label: string; at: string | null; state: "done" | "running" | "waiting" | "failed" | "off"; note: string };
  const stages: Stage[] = [
    { label: "Requested", at: action.requestedAt, state: "done", note: `code ${action.code}` },
    {
      label: action.status === "pending_approval" ? "Your approval" : decidedWord,
      at: action.decidedAt,
      state: action.status === "pending_approval" ? "waiting" : rejected || expired ? "failed" : "done",
      note: action.status === "pending_approval" ? "waiting for you" : action.decidedVia ? `on ${action.decidedVia === "whatsapp" ? "WhatsApp" : "the dashboard"}` : expired ? "nobody answered in time" : "",
    },
    {
      label: "Running on the server",
      at: action.startedAt,
      state: rejected || expired ? "off" : action.status === "running" || action.status === "approved" ? "running" : action.startedAt ? "done" : "off",
      note: action.status === "approved" ? "waiting for the collector" : action.startedAt ? "by the collector" : "",
    },
    {
      label: failed ? "Failed" : "Finished",
      at: action.finishedAt,
      state: failed ? "failed" : action.status === "succeeded" ? "done" : "off",
      note: action.finishedAt && action.startedAt ? `took ${secs(Date.parse(action.finishedAt) - Date.parse(action.startedAt))}` : "",
    },
  ];
  const dot: Record<Stage["state"], string> = {
    done: "bg-gradient-to-br from-emerald-500 to-teal-500 text-white",
    running: "bg-gradient-to-br from-indigo-500 to-sky-500 text-white",
    waiting: "bg-gradient-to-br from-amber-400 to-orange-500 text-white",
    failed: "bg-gradient-to-br from-red-500 to-rose-600 text-white",
    off: "bg-slate-200 text-slate-400",
  };

  return (
    <div className="rounded-2xl border border-edge bg-white/90 p-4">
      <p className="flex flex-wrap items-center gap-2 text-[15px] font-bold">
        {describeAction(action.action, action.target)}
        <code className="rounded-md bg-indigo-50 px-1.5 font-mono text-xs text-indigo-700 ring-1 ring-indigo-200">{action.code}</code>
      </p>
      {action.reason && <p className="text-[13px] text-dim">Why: {action.reason}</p>}

      <ol className="mt-4 grid grid-cols-2 gap-3 md:grid-cols-4">
        {stages.map((s, i) => (
          <li key={s.label} className="relative">
            {i < stages.length - 1 && <span aria-hidden className={`absolute top-5 left-11 hidden h-0.5 w-[calc(100%-2.75rem)] md:block ${stages[i + 1].state === "off" ? "bg-slate-200" : "bg-gradient-to-r from-emerald-400 to-indigo-400"}`} />}
            <span className={`block3d relative grid size-10 place-items-center rounded-xl ${dot[s.state]}`} style={{ "--side": s.state === "off" ? "#94a3b8" : "rgba(15,23,42,0.35)" } as React.CSSProperties}>
              {(s.state === "running" || s.state === "waiting") && <span aria-hidden className="ping-ring absolute inset-0 rounded-xl bg-white/40" />}
              {s.state === "done" ? <CheckCircle2 aria-hidden className="size-5" /> : s.state === "failed" ? <XCircle aria-hidden className="size-5" /> : s.state === "waiting" ? <Hourglass aria-hidden className="size-5" /> : s.state === "running" ? <StateIcon state="running" size={18} /> : <Clock3 aria-hidden className="size-5" />}
            </span>
            <p className={`mt-2 text-[13px] font-bold ${s.state === "off" ? "text-slate-400" : "text-slate-800"}`}>{s.label}</p>
            <p className="text-xs text-dim">
              {s.at ? `${new Date(s.at).toLocaleTimeString()} · ${ago(s.at, now)}` : s.state === "off" ? "not yet" : ""}
              {s.note ? <span className="block">{s.note}</span> : null}
            </p>
          </li>
        ))}
      </ol>

      {action.detail && <pre className="scroll-soft mt-4 max-h-40 overflow-auto rounded-xl bg-slate-950 p-3 font-mono text-[12.5px] leading-relaxed whitespace-pre-wrap text-slate-100">{action.detail}</pre>}
      {action.output && (
        <details className="mt-3 text-sm">
          <summary className="cursor-pointer font-semibold text-indigo-700 hover:underline">What the server printed</summary>
          <pre className="scroll-soft mt-2 max-h-56 overflow-auto rounded-xl bg-slate-950 p-3 font-mono text-[12px] whitespace-pre-wrap text-emerald-200">{action.output}</pre>
        </details>
      )}
      {action.error && <p className="mt-3 rounded-xl border border-red-200 bg-red-50 p-3 text-[13px] text-red-800">{action.error}</p>}
    </div>
  );
}
