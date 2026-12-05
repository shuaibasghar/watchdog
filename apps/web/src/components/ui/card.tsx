import { CountUp, Tilt } from "@/components/ui/tilt";

export function Card({ className = "", children }: { className?: string; children: React.ReactNode }) {
  return <section className={`panel rise p-5 ${className}`}>{children}</section>;
}

/** The colour of a status tile. */
export type StatTone = "up" | "down" | "degraded" | "unknown" | "incidents";

/** Each tone has a colour AND an icon, so the meaning never rests on colour alone (WCAG 1.4.1). */
const STAT_TONES: Record<StatTone, { value: string; chip: string; card: string; icon: React.ReactNode }> = {
  up: {
    value: "text-cyan",
    chip: "from-indigo-500 to-teal-500",
    card: "",
    icon: <path className="draw" d="M5 12.5l4.5 4.5L19 7.5" />,
  },
  down: {
    value: "text-neon-red",
    chip: "from-red-500 to-rose-600",
    card: "glow-critical",
    icon: <path className="draw" d="M12 5v14M5.5 12.5L12 19l6.5-6.5" />,
  },
  degraded: {
    value: "text-neon-amber",
    chip: "from-amber-400 to-orange-500",
    card: "",
    icon: <path className="draw" d="M3 17l6-6 4 4 8-8M15 7h6v6" />,
  },
  unknown: {
    value: "text-dim",
    chip: "from-slate-400 to-slate-500",
    card: "",
    icon: <path className="draw" d="M9.5 9a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6V14M12 17.5h.01" />,
  },
  incidents: {
    value: "text-neon-red",
    chip: "from-pink-500 to-red-500",
    card: "glow-critical",
    icon: <path className="draw" d="M18 8a6 6 0 1 0-12 0c0 7-3 9-3 9h18s-3-2-3-9M13.7 21a2 2 0 0 1-3.4 0" />,
  },
};

/**
 * A number with a label. With a `tone` it is a status tile: a 3D tile that tilts towards the pointer, an icon chip, a number
 * that counts up when it changes, and a red pulse when the number is something to worry about (`active` false keeps a zero calm).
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
  if (!tone) {
    return (
      <Card>
        <p className="text-[11px] font-semibold uppercase tracking-[0.08em] text-dim">{label}</p>
        <p className="mt-2 font-mono text-2xl font-semibold">{value}</p>
        {hint && <p className="mt-1.5 text-xs text-dim">{hint}</p>}
      </Card>
    );
  }
  const style = STAT_TONES[tone];
  const on = active;
  return (
    <Tilt as="section" className={`panel rise relative overflow-hidden p-4 ${on ? style.card : ""}`}>
      <div className="flex items-start justify-between gap-2">
        <p className="text-[11px] font-semibold uppercase tracking-[0.08em] text-dim">{label}</p>
        <span aria-hidden className={`pop grid size-9 place-items-center rounded-xl bg-gradient-to-br text-white shadow-lg ${on ? style.chip : "from-slate-300 to-slate-400"}`}>
          <svg viewBox="0 0 24 24" className="size-[18px]" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
            {style.icon}
          </svg>
        </span>
      </div>
      <p className={`pop mt-1 font-mono text-[32px] leading-none font-bold ${on ? style.value : "text-foreground/45"}`}>
        {typeof value === "number" ? <CountUp value={value} /> : value}
      </p>
      {hint && <p className="mt-2 text-xs text-dim">{hint}</p>}
    </Tilt>
  );
}

export function PageHeader({ title, subtitle, action }: { title: string; subtitle?: string; action?: React.ReactNode }) {
  return (
    <div className="rise mb-6 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="bg-gradient-to-r from-slate-900 via-indigo-800 to-teal-700 bg-clip-text text-[28px] font-extrabold tracking-tight text-transparent">{title}</h1>
        {subtitle && <p className="mt-1 text-sm text-dim">{subtitle}</p>}
      </div>
      {action}
    </div>
  );
}

/** The main button: solid indigo with depth; it lifts on hover and presses down on click. */
export const buttonClass =
  "inline-flex items-center justify-center gap-2 rounded-xl bg-gradient-to-b from-indigo-500 to-indigo-600 px-4 py-2 text-sm font-semibold text-white shadow-[0_1px_0_rgba(255,255,255,0.25)_inset,0_6px_16px_-4px_rgba(79,70,229,0.55)] transition duration-200 hover:-translate-y-0.5 hover:shadow-[0_1px_0_rgba(255,255,255,0.25)_inset,0_10px_22px_-6px_rgba(79,70,229,0.6)] active:translate-y-0 active:shadow-[0_2px_6px_-2px_rgba(79,70,229,0.5)] disabled:translate-y-0 disabled:opacity-50 disabled:shadow-none";
/** A quieter button for the second choice. */
export const outlineButtonClass =
  "inline-flex items-center justify-center gap-2 rounded-xl border border-edge bg-white/80 px-4 py-2 text-sm font-medium text-slate-700 shadow-[0_1px_2px_rgba(15,23,42,0.06)] transition duration-200 hover:-translate-y-0.5 hover:border-indigo-300 hover:text-indigo-700 hover:shadow-[0_6px_16px_-6px_rgba(79,70,229,0.3)] active:translate-y-0 disabled:translate-y-0 disabled:opacity-50";
