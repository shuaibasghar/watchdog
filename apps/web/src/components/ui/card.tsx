import { CircleArrowDown, CircleCheck, CircleHelp, Gauge, Siren, type LucideIcon } from "lucide-react";
import { CountUp, Tilt } from "@/components/ui/tilt";

export function Card({ className = "", children }: { className?: string; children: React.ReactNode }) {
  return <section className={`panel card3d rise p-5 ${className}`}>{children}</section>;
}

/** The colour of a status tile. */
export type StatTone = "up" | "down" | "degraded" | "unknown" | "incidents";

/** Each tone has a colour AND an icon, so the meaning never rests on colour alone (WCAG 1.4.1). */
const STAT_TONES: Record<StatTone, { value: string; chip: string; card: string; Icon: LucideIcon }> = {
  up: { value: "text-emerald-700", chip: "from-emerald-500 to-teal-500", card: "", Icon: CircleCheck },
  down: { value: "text-neon-red", chip: "from-red-500 to-rose-600", card: "glow-critical", Icon: CircleArrowDown },
  degraded: { value: "text-neon-amber", chip: "from-amber-400 to-orange-500", card: "", Icon: Gauge },
  unknown: { value: "text-slate-700", chip: "from-slate-500 to-slate-600", card: "", Icon: CircleHelp },
  incidents: { value: "text-neon-red", chip: "from-pink-500 to-red-500", card: "glow-critical", Icon: Siren },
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
  icon,
}: {
  label: string;
  value: React.ReactNode;
  hint?: string;
  tone?: StatTone;
  active?: boolean;
  /** For a tile without a tone: an icon shown in the chip. */
  icon?: LucideIcon;
}) {
  if (!tone) {
    const Icon = icon;
    return (
      <Card className="p-4">
        <div className="flex items-center gap-2.5">
          {Icon && (
            <span aria-hidden className="grid size-9 shrink-0 place-items-center rounded-xl bg-gradient-to-br from-indigo-500 to-teal-500 text-white shadow-md">
              <Icon className="size-[18px]" strokeWidth={2.2} />
            </span>
          )}
          <p className="min-w-0 truncate text-xs font-semibold tracking-[0.06em] text-slate-600 uppercase">{label}</p>
        </div>
        <p className="mt-3 text-[28px] leading-none font-extrabold tracking-tight tabular-nums">{value}</p>
        {hint && <p className="mt-2 text-[13px] text-dim">{hint}</p>}
      </Card>
    );
  }
  const style = STAT_TONES[tone];
  const on = active;
  return (
    <Tilt as="section" className={`panel rise relative min-w-0 overflow-hidden p-4 ${on ? style.card : ""}`}>
      <div className="flex items-center gap-2.5">
        <span aria-hidden className={`pop grid size-9 shrink-0 place-items-center rounded-xl bg-gradient-to-br text-white shadow-md ${on ? style.chip : "from-slate-300 to-slate-400"}`}>
          <style.Icon className="size-[18px]" strokeWidth={2.3} />
        </span>
        <p className="min-w-0 truncate text-xs font-semibold tracking-[0.06em] text-slate-600 uppercase" title={label}>
          {label}
        </p>
      </div>
      <p className={`pop mt-3 text-[32px] leading-none font-extrabold tracking-tight tabular-nums ${on ? style.value : "text-slate-400"}`}>
        {typeof value === "number" ? <CountUp value={value} /> : value}
      </p>
      {hint && <p className="mt-2 truncate text-[13px] text-dim">{hint}</p>}
    </Tilt>
  );
}

export function PageHeader({ title, subtitle, action }: { title: string; subtitle?: string; action?: React.ReactNode }) {
  return (
    <div className="rise mb-6 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="bg-gradient-to-r from-slate-900 via-indigo-800 to-teal-700 bg-clip-text text-2xl font-extrabold tracking-tight text-transparent sm:text-[28px]">{title}</h1>
        {subtitle && <p className="mt-1 max-w-3xl text-[15px] text-dim">{subtitle}</p>}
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
