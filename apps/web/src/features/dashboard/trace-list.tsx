import { Badge } from "@/components/ui/status-badge";
import { formatDateTime } from "@/lib/format";
import type { TraceStep } from "@/types/dashboard";

const KIND: Record<TraceStep["kind"], { label: string; tone: "gray" | "amber" | "green" | "cyan"; dot: string }> = {
  observation: { label: "Saw", tone: "gray", dot: "bg-slate-400" },
  tool: { label: "Checked", tone: "cyan", dot: "bg-indigo-500" },
  decision: { label: "Decided", tone: "amber", dot: "bg-amber-500" },
  approval: { label: "Approval", tone: "green", dot: "bg-emerald-500" },
};

/** The steps the agent took, in order, as a timeline that unfolds one step after the other. */
export function TraceList({ steps }: { steps: TraceStep[] }) {
  return (
    <ol className="relative space-y-4 border-l-2 border-indigo-100 pl-5">
      {steps.map((step, index) => (
        <li key={step.id} className="slide-in relative" style={{ animationDelay: `${index * 60}ms` }}>
          <span aria-hidden className={`absolute top-1.5 -left-[27px] size-3 rounded-full ring-4 ring-white ${KIND[step.kind].dot}`} />
          <p className="flex flex-wrap items-center gap-2 text-sm font-semibold">
            <Badge tone={KIND[step.kind].tone}>{KIND[step.kind].label}</Badge>
            {step.kind === "tool" ? <code className="rounded-md bg-indigo-50 px-1.5 py-0.5 font-mono text-xs text-indigo-700">{step.title}</code> : step.title}
          </p>
          <p className="mt-1 text-sm text-slate-700">{step.detail}</p>
          <p className="mt-0.5 text-xs text-dim">{formatDateTime(step.at)}</p>
        </li>
      ))}
    </ol>
  );
}
