"use client";

import { useState } from "react";
import { CheckCircle2, CircleHelp, Loader2, Search, Sparkles, Wrench } from "lucide-react";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/status-badge";
import { roleOf } from "@/lib/agent-roles";
import { formatDateTime, formatSpan, humanize } from "@/lib/format";
import type { AgentRunRecord, AgentRunStep, Diagnosis } from "@/types/dashboard";
import { useDiagnoseIncident, useIncidentRecovery, useIncidentRuns } from "./hooks";

const CONFIDENCE_TONE = { high: "green", medium: "amber", low: "amber", unsure: "gray" } as const;

/**
 * The agent's diagnosis of the incident, and the button that asks for one. The rules open an incident from numbers alone; the agent
 * is run only when asked (each run uses model tokens), and what it finds is saved on the incident.
 */
export function DiagnosisCard({ incidentId, diagnosis }: { incidentId: string; diagnosis: Diagnosis | null }) {
  const diagnose = useDiagnoseIncident(incidentId);
  const busy = diagnose.isPending;

  return (
    <Card className="mb-6">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <h2 className="flex items-center gap-2 font-semibold">
          <Sparkles aria-hidden className="size-4 text-indigo-600" /> Diagnosis
        </h2>
        <button
          type="button"
          onClick={() => diagnose.mutate()}
          disabled={busy}
          className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-3.5 py-2 text-sm font-semibold text-white shadow-sm transition hover:bg-indigo-700 disabled:opacity-70"
        >
          {busy ? <Loader2 aria-hidden className="size-4 animate-spin" /> : <Search aria-hidden className="size-4" />}
          {busy ? "Investigating…" : diagnosis ? "Diagnose again" : "Diagnose with the agent"}
        </button>
      </div>

      {busy && (
        <p className="mb-3 rounded-lg bg-indigo-50 px-3 py-2 text-sm text-indigo-900" role="status">
          The agent is looking at the server now (processes, containers, metrics, recent errors). This takes about half a minute; the
          steps appear below as they finish.
        </p>
      )}
      {diagnose.isError && (
        <p className="mb-3 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-800" role="alert">
          {diagnose.error.message}
        </p>
      )}

      {diagnosis === null ? (
        <p className="text-sm text-dim">
          Not diagnosed yet. A rule opened this incident from the numbers alone (shown under &quot;What the rule saw&quot;); it does not say
          why. Press the button and the agent investigates with its tools and names the likely cause, or says it is unsure. Nothing is
          run on your server without your approval.
        </p>
      ) : (
        <div className="space-y-3 text-sm">
          <div className="grid gap-2 sm:grid-cols-[1fr_auto]">
            <p>
              {diagnosis.likelyCause ? (
                <>
                  Likely cause: <strong className="text-base">{humanize(diagnosis.likelyCause)}</strong>
                </>
              ) : (
                <>
                  The agent is <strong>unsure</strong>: no cause was strong enough to name, so it did not guess.
                </>
              )}
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone={CONFIDENCE_TONE[diagnosis.confidence]}>{humanize(diagnosis.confidence)} confidence</Badge>
            </div>
          </div>

          <dl className="grid grid-cols-2 gap-2 sm:grid-cols-3">
            <Fact label="Evidence" value={`${diagnosis.evidenceCount} tool result${diagnosis.evidenceCount === 1 ? "" : "s"}`} />
            {diagnosis.toolCalls !== undefined && <Fact label="Tools called" value={String(diagnosis.toolCalls)} />}
            {diagnosis.diagnosedAt && <Fact label="Diagnosed" value={formatDateTime(diagnosis.diagnosedAt)} />}
          </dl>

          {diagnosis.explanation && (
            <div>
              <h3 className="mb-0.5 text-xs font-semibold tracking-wide text-dim uppercase">Why</h3>
              <p>{diagnosis.explanation}</p>
            </div>
          )}
          {diagnosis.otherCauses && diagnosis.otherCauses.length > 0 && (
            <div>
              <h3 className="mb-1 text-xs font-semibold tracking-wide text-dim uppercase">Also weighed (ranked lower)</h3>
              <ul className="flex flex-wrap gap-1.5">
                {diagnosis.otherCauses.map((c) => (
                  <li key={c} className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs text-slate-700">
                    {humanize(c)}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {diagnosis.reply && (
            <div>
              <h3 className="mb-0.5 text-xs font-semibold tracking-wide text-dim uppercase">The agent&apos;s answer</h3>
              <p className="rounded-lg bg-slate-50 px-3 py-2 whitespace-pre-wrap">{diagnosis.reply}</p>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg bg-slate-50 px-3 py-2">
      <dt className="text-[11px] font-semibold tracking-wide text-dim uppercase">{label}</dt>
      <dd className="text-sm font-semibold">{value}</dd>
    </div>
  );
}

/** Every investigation of this incident: which tools ran, how many times, with what, what each found, and what it cost. */
export function InvestigationCard({ incidentId }: { incidentId: string }) {
  const runs = useIncidentRuns(incidentId);
  const list = runs.data ?? [];
  if (list.length === 0) return null;
  return (
    <Card className="mb-6">
      <h2 className="mb-1 flex items-center gap-2 font-semibold">
        <Wrench aria-hidden className="size-4 text-teal-600" /> How the agent investigated
      </h2>
      <p className="mb-3 text-xs text-dim">Every step of each investigation, in order: who did it, which tool, with what, and what it found.</p>
      <div className="space-y-4">
        {list.map((run, i) => (
          <RunBlock key={run.id} run={run} open={i === 0} />
        ))}
      </div>
    </Card>
  );
}

function RunBlock({ run, open: startOpen }: { run: AgentRunRecord; open: boolean }) {
  const [open, setOpen] = useState(startOpen);
  const tools = run.steps.filter((s) => s.tool && s.type === "tool");
  const counts = new Map<string, number>();
  for (const s of tools) counts.set(s.tool!, (counts.get(s.tool!) ?? 0) + 1);
  const took = run.finishedAt ? Date.parse(run.finishedAt) - Date.parse(run.startedAt) : null;

  return (
    <article className="rounded-xl border border-edge bg-white/70">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} className="flex w-full flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2.5 text-left">
        <span className="text-sm font-semibold">{formatDateTime(run.startedAt)}</span>
        <Badge tone={run.status === "failed" ? "red" : run.status === "running" ? "cyan" : "green"}>
          {run.status === "running" ? "Running" : humanize(run.outcome ?? run.status)}
        </Badge>
        <span className="text-xs text-dim">
          {tools.length} tool call{tools.length === 1 ? "" : "s"} · {run.steps.length} steps
          {took !== null && ` · ${formatSpan(took)}`}
          {run.model && ` · ${run.model}`}
          {` · ${(run.promptTokens + run.completionTokens).toLocaleString()} tokens`}
        </span>
        <span aria-hidden className="ml-auto text-xs text-dim">{open ? "Hide" : "Show"}</span>
      </button>

      {open && (
        <div className="border-t border-edge px-3 py-3">
          {counts.size > 0 && (
            <div className="mb-3">
              <h3 className="mb-1 text-xs font-semibold tracking-wide text-dim uppercase">Tools used ({counts.size} different, {tools.length} calls)</h3>
              <ul className="flex flex-wrap gap-1.5">
                {[...counts].map(([tool, n]) => (
                  <li key={tool} className="rounded-full bg-teal-50 px-2.5 py-0.5 font-mono text-xs text-teal-800 ring-1 ring-teal-200">
                    {tool}
                    {n > 1 && <span className="ml-1 font-sans font-semibold">×{n}</span>}
                  </li>
                ))}
              </ul>
            </div>
          )}
          <ol className="space-y-2">
            {run.steps.map((step) => (
              <StepRow key={step.index} step={step} />
            ))}
          </ol>
          {run.error && <p className="mt-2 rounded-lg bg-red-50 px-3 py-2 text-xs text-red-800">{run.error}</p>}
        </div>
      )}
    </article>
  );
}

const BY_COLOUR: Record<AgentRunStep["by"], string> = {
  llm: "bg-indigo-100 text-indigo-800",
  tool: "bg-teal-100 text-teal-800",
  code: "bg-slate-100 text-slate-700",
  owner: "bg-amber-100 text-amber-800",
};

function StepRow({ step }: { step: AgentRunStep }) {
  const role = roleOf(step.type, step.tool);
  const args = step.args && Object.keys(step.args).length > 0 ? JSON.stringify(step.args) : null;
  return (
    <li className="grid grid-cols-[1.75rem_1fr] gap-2 text-sm">
      <span className="grid size-7 place-items-center rounded-full bg-slate-100 text-xs font-bold text-slate-600">{step.index}</span>
      <div className="min-w-0">
        <p className="flex flex-wrap items-center gap-1.5">
          <span className={`rounded px-1.5 py-0.5 text-[11px] font-semibold ${BY_COLOUR[role.by]}`}>{role.agent}</span>
          {step.tool && <code className="font-mono text-xs font-semibold">{step.tool}</code>}
          {step.durationMs !== null && <span className="text-[11px] text-dim">{formatSpan(step.durationMs)}</span>}
        </p>
        {args && <p className="mt-0.5 truncate font-mono text-[11px] text-dim" title={args}>{args}</p>}
        <p className="mt-0.5 break-words">{step.summary}</p>
      </div>
    </li>
  );
}

/** Why a resolved incident ended: the action that fixed it, or the readings going back to normal by themselves. */
export function RecoveryCard({ incidentId, resolved }: { incidentId: string; resolved: boolean }) {
  const recovery = useIncidentRecovery(incidentId, resolved);
  const data = recovery.data;
  if (!resolved || !data) return null;
  const Icon = data.how === "unknown" ? CircleHelp : CheckCircle2;
  return (
    <Card className="mb-6">
      <h2 className="mb-2 flex items-center gap-2 font-semibold">
        <Icon aria-hidden className={`size-4 ${data.how === "unknown" ? "text-slate-500" : "text-emerald-600"}`} /> How it was resolved
      </h2>
      <p className="text-sm">{data.summary}</p>
      {data.readings.length > 0 && (
        <div className="mt-3 overflow-x-auto">
          <table className="w-full min-w-[22rem] text-sm">
            <thead>
              <tr className="text-left text-[11px] tracking-wide text-dim uppercase">
                <th className="py-1 pr-3 font-semibold">Measured</th>
                <th className="py-1 pr-3 font-semibold">Before the end</th>
                <th className="py-1 pr-3 font-semibold">After the end</th>
                <th className="py-1 font-semibold">Limit</th>
              </tr>
            </thead>
            <tbody>
              {data.readings.map((r) => (
                <tr key={r.label} className="border-t border-edge">
                  <td className="py-1.5 pr-3 font-medium">{r.label}</td>
                  <td className="py-1.5 pr-3">{r.before ?? "not kept"}</td>
                  <td className="py-1.5 pr-3 font-semibold text-emerald-700">{r.after ?? "not kept"}</td>
                  <td className="py-1.5">{r.limit ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-1 text-[11px] text-dim">Averages of the last readings before it closed and the first ones after.</p>
        </div>
      )}
    </Card>
  );
}
