type Tone = "green" | "red" | "amber" | "gray";

const tones: Record<Tone, string> = {
  green: "bg-green-600/15 text-green-800 dark:text-green-300",
  red: "bg-red-600/15 text-red-800 dark:text-red-300",
  amber: "bg-amber-500/20 text-amber-900 dark:text-amber-300",
  gray: "bg-foreground/10 text-foreground/70",
};

const dots: Record<Tone, string> = {
  green: "bg-green-600",
  red: "bg-red-600",
  amber: "bg-amber-500",
  gray: "bg-foreground/40",
};

/** A small coloured pill with a dot. The text carries the meaning; the colour is only a hint. */
export function Badge({ tone, children }: { tone: Tone; children: React.ReactNode }) {
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium ${tones[tone]}`}>
      <span aria-hidden className={`size-1.5 rounded-full ${dots[tone]}`} />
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
