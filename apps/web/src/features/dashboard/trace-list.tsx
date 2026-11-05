import { Badge } from "@/components/ui/status-badge";
import { formatDateTime } from "@/lib/format";
import type { TraceStep } from "@/types/dashboard";

const KIND: Record<TraceStep["kind"], { label: string; tone: "gray" | "amber" | "green" | "red" }> = {
  observation: { label: "Saw", tone: "gray" },
  tool: { label: "Checked", tone: "gray" },
  decision: { label: "Decided", tone: "amber" },
  approval: { label: "Approval", tone: "green" },
};

/** The steps the agent took, in order. Used for incidents and for the chat trace panel. */
export function TraceList({ steps }: { steps: TraceStep[] }) {
  return (
    <ol className="space-y-4 border-l border-foreground/20 pl-4">
      {steps.map((step) => (
        <li key={step.id} className="relative">
          <span aria-hidden className="absolute top-1.5 -left-[21px] size-2.5 rounded-full bg-foreground/40" />
          <p className="flex flex-wrap items-center gap-2 text-sm font-medium">
            <Badge tone={KIND[step.kind].tone}>{KIND[step.kind].label}</Badge>
            {step.title}
          </p>
          <p className="mt-1 text-sm opacity-80">{step.detail}</p>
          <p className="mt-0.5 text-xs opacity-50">{formatDateTime(step.at)}</p>
        </li>
      ))}
    </ol>
  );
}
