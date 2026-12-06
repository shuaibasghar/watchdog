"use client";

/**
 * A checkbox and a switch with their own look, built on the real controls so the keyboard, screen readers and forms work as usual:
 * - Checkbox: a native <input type="checkbox"> (hidden but focusable) drives a drawn box; the tick draws itself in when checked.
 * - Switch: a <button role="switch"> with a knob that slides and shows a tick or a cross, so "on" never rests on colour alone (WCAG 1.4.1).
 * Both have a 3:1 edge against the background (WCAG 1.4.11), a visible focus ring and a hover state (HCI: affordance and feedback).
 */
export function Checkbox({
  checked,
  onChange,
  disabled,
  children,
  className = "",
  align = "center",
}: {
  checked: boolean;
  onChange: (checked: boolean) => void;
  disabled?: boolean;
  children?: React.ReactNode;
  className?: string;
  align?: "center" | "start";
}) {
  return (
    <label
      className={`group flex cursor-pointer gap-3 rounded-xl text-sm select-none ${align === "start" ? "items-start" : "items-center"} ${
        disabled ? "cursor-not-allowed opacity-50" : ""
      } ${className}`}
    >
      <input type="checkbox" className="peer sr-only" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      <span
        aria-hidden
        className={`relative grid size-[22px] shrink-0 place-items-center rounded-[7px] border-2 transition-all duration-200 ease-out peer-focus-visible:ring-4 peer-focus-visible:ring-indigo-200 ${
          align === "start" ? "mt-px" : ""
        } ${
          checked
            ? "scale-100 border-transparent bg-gradient-to-br from-indigo-500 to-teal-500 shadow-[0_6px_14px_-4px_rgba(79,70,229,0.55)]"
            : "border-slate-400 bg-white group-hover:border-indigo-500 group-hover:shadow-[0_0_0_4px_rgba(99,102,241,0.12)]"
        } group-active:scale-90`}
      >
        <svg viewBox="0 0 24 24" className="size-4 text-white" fill="none" stroke="currentColor" strokeWidth="3.2" strokeLinecap="round" strokeLinejoin="round">
          <path
            d="M5 12.5l4.5 4.5L19 7.5"
            style={{ strokeDasharray: 24, strokeDashoffset: checked ? 0 : 24, transition: "stroke-dashoffset 0.28s cubic-bezier(0.65,0,0.35,1) 0.05s" }}
          />
        </svg>
        {checked && <span className="ping-once absolute inset-0 rounded-[7px] ring-2 ring-indigo-400" />}
      </span>
      {children && <span className="min-w-0 flex-1 leading-snug">{children}</span>}
    </label>
  );
}

export function Switch({
  checked,
  onChange,
  disabled,
  label,
  busy,
}: {
  checked: boolean;
  onChange: (checked: boolean) => void;
  disabled?: boolean;
  /** Read out by screen readers: what the switch turns on. */
  label: string;
  /** While the change is being saved: the knob shows a small spinner. */
  busy?: boolean;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      aria-busy={busy || undefined}
      disabled={disabled || busy}
      onClick={() => onChange(!checked)}
      className={`group relative inline-flex h-7 w-[52px] shrink-0 items-center rounded-full p-[3px] transition-all duration-300 disabled:cursor-not-allowed disabled:opacity-50 ${
        checked
          ? "bg-gradient-to-r from-indigo-500 to-teal-500 shadow-[inset_0_1px_2px_rgba(15,23,42,0.2),0_6px_16px_-6px_rgba(79,70,229,0.6)]"
          : "bg-slate-300 shadow-[inset_0_1px_3px_rgba(15,23,42,0.25)] hover:bg-slate-400/80"
      }`}
    >
      <span
        aria-hidden
        className={`grid size-[22px] place-items-center rounded-full bg-white shadow-[0_2px_6px_rgba(15,23,42,0.3)] transition-transform duration-300 ease-[cubic-bezier(0.34,1.56,0.64,1)] group-active:scale-90 ${
          checked ? "translate-x-6" : "translate-x-0"
        }`}
      >
        {busy ? (
          <span className="size-3 rounded-full border-2 border-indigo-200 border-t-indigo-600 spin" />
        ) : (
          <svg viewBox="0 0 24 24" className={`size-3 ${checked ? "text-indigo-600" : "text-slate-500"}`} fill="none" stroke="currentColor" strokeWidth="3.5" strokeLinecap="round" strokeLinejoin="round">
            {checked ? <path d="M5 12.5l4.5 4.5L19 7.5" /> : <path d="M7 7l10 10M17 7L7 17" />}
          </svg>
        )}
      </span>
    </button>
  );
}
