type Tone = "cyan" | "green" | "red" | "amber" | "gray";

const tones: Record<Tone, string> = {
  cyan: "border-cyan/25 bg-cyan/12 text-cyan",
  green: "border-neon-green/25 bg-neon-green/10 text-neon-green",
  red: "border-neon-red/35 bg-neon-red/15 text-neon-red",
  amber: "border-neon-amber/30 bg-neon-amber/12 text-neon-amber",
  gray: "border-slate-400/25 bg-slate-400/10 text-slate-400",
};

const dots: Record<Tone, string> = {
  cyan: "bg-cyan shadow-[0_0_8px_var(--cyan)]",
  green: "bg-neon-green shadow-[0_0_8px_var(--green)]",
  red: "bg-neon-red shadow-[0_0_8px_var(--red)]",
  amber: "bg-neon-amber shadow-[0_0_8px_var(--amber)]",
  gray: "bg-slate-500",
};

/** A small glowing pill with a dot. The text carries the meaning; the colour is only a hint. */
export function Badge({ tone, children }: { tone: Tone; children: React.ReactNode }) {
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${tones[tone]}`}>
      <span aria-hidden className={`size-1.5 rounded-full ${dots[tone]}`} />
      {children}
    </span>
  );
}

export function SiteStatusBadge({ status }: { status: "up" | "down" | "degraded" | "unknown" | "unverified" }) {
  switch (status) {
    case "up":
      return <Badge tone="cyan">Up</Badge>;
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
