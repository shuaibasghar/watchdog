type Tone = "cyan" | "green" | "red" | "amber" | "gray";

/** Soft tinted pills. Each text colour passes 4.5:1 on its own tint (WCAG AA). */
const tones: Record<Tone, string> = {
  cyan: "border-indigo-200 bg-indigo-50 text-indigo-700",
  green: "border-emerald-200 bg-emerald-50 text-emerald-800",
  red: "border-red-200 bg-red-50 text-red-700",
  amber: "border-amber-200 bg-amber-50 text-amber-800",
  gray: "border-slate-200 bg-slate-100 text-slate-600",
};

const dots: Record<Tone, string> = {
  cyan: "bg-indigo-500",
  green: "bg-emerald-500",
  red: "bg-red-500",
  amber: "bg-amber-500",
  gray: "bg-slate-400",
};

/** A small pill with a live dot that sends out a ring. The text carries the meaning; the colour is only a hint. */
export function Badge({ tone, children }: { tone: Tone; children: React.ReactNode }) {
  const live = tone !== "gray";
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${tones[tone]}`}>
      <span aria-hidden className="relative inline-flex size-1.5">
        {live && <span className={`ping-ring absolute inset-0 rounded-full ${dots[tone]}`} />}
        <span className={`relative size-1.5 rounded-full ${dots[tone]}`} />
      </span>
      {children}
    </span>
  );
}

export function SiteStatusBadge({ status }: { status: "up" | "down" | "degraded" | "unknown" | "unverified" }) {
  switch (status) {
    case "up":
      return <Badge tone="green">Up</Badge>;
    case "down":
      return <Badge tone="red">Down</Badge>;
    case "degraded":
      return <Badge tone="amber">Degraded</Badge>;
    case "unknown":
      return <Badge tone="gray">Unknown</Badge>;
    case "unverified":
      return <Badge tone="gray">Unverified</Badge>;
  }
}
