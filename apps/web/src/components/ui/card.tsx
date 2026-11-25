export function Card({ className = "", children }: { className?: string; children: React.ReactNode }) {
  return <section className={`panel p-5 ${className}`}>{children}</section>;
}

/** The colour of the big number of a StatCard. */
export type StatTone = "up" | "down" | "degraded" | "unknown" | "incidents";

const STAT_TONES: Record<StatTone, { value: string; card: string }> = {
  up: { value: "text-cyan [text-shadow:0_0_20px_rgba(0,240,255,0.5)]", card: "" },
  down: { value: "text-neon-red [text-shadow:0_0_24px_rgba(255,59,92,0.6)]", card: "glow-critical" },
  degraded: { value: "text-neon-amber [text-shadow:0_0_18px_rgba(255,176,32,0.45)]", card: "" },
  unknown: { value: "text-slate-400", card: "" },
  incidents: { value: "text-neon-red [text-shadow:0_0_24px_rgba(255,59,92,0.55)]", card: "glow-critical" },
};

/**
 * A number with a label. With a `tone` it is a status tile: a big glowing number, and a red pulse when the number is
 * something to worry about (`active` false keeps a zero calm).
 */
export function StatCard({
  label,
  value,
  hint,
  tone,
  active = true,
}: {
  label: string;
  value: React.ReactNode;
  hint?: string;
  tone?: StatTone;
  active?: boolean;
}) {
  const style = tone ? STAT_TONES[tone] : null;
  return (
    <Card className={`${tone ? "text-center transition-transform hover:-translate-y-0.5" : ""} ${style && active ? style.card : ""}`}>
      <p className="text-[11px] font-semibold uppercase tracking-[0.08em] text-dim">{label}</p>
      <p className={`mt-2 font-mono ${tone ? "text-3xl leading-none font-bold" : "text-2xl font-semibold"} ${style && active ? style.value : tone ? "text-foreground/60" : ""}`}>
        {value}
      </p>
      {hint && <p className="mt-1.5 text-xs text-dim">{hint}</p>}
    </Card>
  );
}

export function PageHeader({ title, subtitle, action }: { title: string; subtitle?: string; action?: React.ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-start justify-between gap-3">
      <div>
        <h1 className="text-[26px] font-bold tracking-tight">{title}</h1>
        {subtitle && <p className="mt-1 text-sm text-dim">{subtitle}</p>}
      </div>
      {action}
    </div>
  );
}

/** The main button: a cyan glow, like the Scan button of a control room. */
export const buttonClass =
  "inline-flex items-center justify-center rounded-[10px] border border-cyan/40 bg-gradient-to-br from-cyan/20 to-cyan/10 px-4 py-2 text-sm font-semibold text-cyan shadow-[0_0_20px_rgba(0,240,255,0.15)] transition hover:bg-cyan/25 hover:shadow-[0_0_28px_rgba(0,240,255,0.3)] disabled:opacity-50 disabled:shadow-none";
/** A quieter button for the second choice. */
export const outlineButtonClass =
  "inline-flex items-center justify-center rounded-[10px] border border-edge px-4 py-2 text-sm font-medium text-dim transition hover:border-cyan/40 hover:bg-cyan/5 hover:text-foreground disabled:opacity-50";
