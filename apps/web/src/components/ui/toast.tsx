"use client";

import Link from "next/link";
import { createContext, useCallback, useContext, useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { BellRing, Check, Info, X } from "lucide-react";
import { WatchDogLoader } from "@/components/ui/loader";

/**
 * The action spotlight: every action (something you did, or something WatchDog did on your server) is announced in a big box in the
 * middle of the screen, over a dimmed page, so it cannot be missed. HCI rules it follows:
 * - visibility of system status: a big icon, a colour AND a word say what happened (never colour alone);
 * - user control: Escape, the close button, a click outside or "Close all" end it; a success closes itself after a few seconds, but
 *   the countdown stops while the pointer or the keyboard is on the box (WCAG 2.2.1, timing adjustable);
 * - error prevention: errors and requests waiting for approval never close by themselves, and the box never approves anything itself:
 *   it only takes you to the place where you can review it;
 * - accessible: role "alertdialog" for what needs you, focus moves into the box and back where it was, Tab stays inside it,
 *   and people who ask for less motion get no animation.
 * Several at once wait in a queue ("1 of 3").
 */
export type SpotTone = "success" | "error" | "attention" | "info";
export type SpotAction = { label: string; href?: string; onClick?: () => void; primary?: boolean };
export type Spot = {
  tone: SpotTone;
  title: string;
  message: string;
  /** Exact text to show in a code box (a command, a file change, an error). */
  detail?: string | null;
  /** A short line under the message, such as the site and the time. */
  meta?: string;
  actions?: SpotAction[];
  /** Null: stays until closed. Default: success and info close after a few seconds, errors and attention never. */
  autoCloseMs?: number | null;
  /** Something is still running: the dog works (its ring spins) and the box stays until the result replaces it. */
  busy?: boolean;
  /** The same thing seen again (an action's id): its box is updated in place, so "Running" turns into "Done" or "Failed". */
  trackId?: string;
};

type SpotOptions = Partial<Omit<Spot, "tone" | "message">>;

type ToastApi = {
  success: (message: string, options?: SpotOptions) => void;
  error: (message: string, options?: SpotOptions) => void;
  show: (spot: Spot) => void;
};

const AUTO_CLOSE_MS = 4500;
/** Keep a runaway loop from piling up boxes. */
const MAX_QUEUE = 6;

const ToastContext = createContext<ToastApi | null>(null);

export function useToast(): ToastApi {
  const api = useContext(ToastContext);
  if (!api) throw new Error("useToast must be used inside <ToastProvider>");
  return api;
}

type Queued = Spot & { id: number };

export function ToastProvider({ children }: { children: ReactNode }) {
  const [queue, setQueue] = useState<Queued[]>([]);
  const nextId = useRef(0);

  const show = useCallback((spot: Spot) => {
    setQueue((current) => {
      // An update of a box that is shown or waiting: it changes in place (same id, so it is not drawn again from the start).
      const same = spot.trackId ? current.findIndex((q) => q.trackId === spot.trackId) : -1;
      if (same >= 0) return current.map((q, i) => (i === same ? { ...spot, id: q.id } : q));
      const next = [...current, { ...spot, id: nextId.current++ }];
      // The one on screen stays; the oldest waiting ones are dropped first.
      return next.length > MAX_QUEUE ? [next[0], ...next.slice(next.length - MAX_QUEUE + 1)] : next;
    });
  }, []);

  const closeOne = useCallback(() => setQueue((current) => current.slice(1)), []);
  const closeAll = useCallback(() => setQueue([]), []);

  // Stable object, so components that call useToast() do not re-render for every new box.
  const api = useMemo<ToastApi>(
    () => ({
      success: (message, options) => show({ tone: "success", title: "Done", ...options, message }),
      error: (message, options) => show({ tone: "error", title: "That did not work", ...options, message }),
      show,
    }),
    [show],
  );

  const current = queue[0];
  return (
    <ToastContext.Provider value={api}>
      {children}
      {current && <Spotlight key={current.id} spot={current} position={1} total={queue.length} onClose={closeOne} onCloseAll={closeAll} />}
    </ToastContext.Provider>
  );
}

const TONES: Record<SpotTone, { word: string; band: string; medal: string; glow: string; burst: string; text: string; button: string; Icon: typeof Check }> = {
  success: {
    word: "Success",
    band: "from-emerald-500 via-teal-500 to-cyan-500",
    medal: "from-emerald-500 to-teal-600",
    glow: "shadow-[0_30px_80px_-20px_rgba(4,120,87,0.55)]",
    burst: "rgba(16,185,129,0.35)",
    text: "text-emerald-700",
    button: "from-emerald-600 to-teal-600 shadow-[0_10px_24px_-8px_rgba(4,120,87,0.7)]",
    Icon: Check,
  },
  error: {
    word: "Failed",
    band: "from-rose-500 via-red-500 to-orange-500",
    medal: "from-red-500 to-rose-600",
    glow: "shadow-[0_30px_80px_-20px_rgba(220,38,38,0.55)]",
    burst: "rgba(239,68,68,0.32)",
    text: "text-red-700",
    button: "from-red-600 to-rose-600 shadow-[0_10px_24px_-8px_rgba(220,38,38,0.7)]",
    Icon: X,
  },
  attention: {
    word: "Needs you",
    band: "from-amber-400 via-orange-500 to-pink-500",
    medal: "from-amber-500 to-orange-600",
    glow: "shadow-[0_30px_80px_-20px_rgba(217,119,6,0.55)]",
    burst: "rgba(245,158,11,0.35)",
    text: "text-amber-800",
    button: "from-indigo-600 to-indigo-500 shadow-[0_10px_24px_-8px_rgba(79,70,229,0.7)]",
    Icon: BellRing,
  },
  info: {
    word: "Working",
    band: "from-indigo-500 via-violet-500 to-teal-500",
    medal: "from-indigo-500 to-violet-600",
    glow: "shadow-[0_30px_80px_-20px_rgba(79,70,229,0.55)]",
    burst: "rgba(99,102,241,0.32)",
    text: "text-indigo-700",
    button: "from-indigo-600 to-indigo-500 shadow-[0_10px_24px_-8px_rgba(79,70,229,0.7)]",
    Icon: Info,
  },
};

/** How long the box takes to leave (it fades and sinks a little instead of vanishing). */
const LEAVE_MS = 180;

function Spotlight({ spot, position, total, onClose: remove, onCloseAll: removeAll }: { spot: Queued; position: number; total: number; onClose: () => void; onCloseAll: () => void }) {
  const tone = TONES[spot.tone];
  const [leaving, setLeaving] = useState(false);
  const gone = useRef(false);
  const leave = useCallback((then: () => void) => {
    if (gone.current) return; // a second click while it fades out must not close the next box too
    gone.current = true;
    setLeaving(true);
    window.setTimeout(then, LEAVE_MS);
  }, []);
  const onClose = useCallback(() => leave(remove), [leave, remove]);
  const onCloseAll = useCallback(() => leave(removeAll), [leave, removeAll]);
  const titleId = useId();
  const textId = useId();
  const boxRef = useRef<HTMLElement>(null);
  const autoClose = spot.busy ? null : spot.autoCloseMs === undefined ? (spot.tone === "success" || spot.tone === "info" ? AUTO_CLOSE_MS : null) : spot.autoCloseMs;
  const [paused, setPaused] = useState(false);

  // The countdown: a timer for the time that is left, stopped while paused. It starts again when the box changes in place.
  const left = useRef(autoClose ?? 0);
  useEffect(() => {
    left.current = autoClose ?? 0;
  }, [autoClose, spot.tone, spot.title]);
  useEffect(() => {
    if (!autoClose || paused) return;
    const started = Date.now();
    const timer = setTimeout(onClose, left.current);
    return () => {
      clearTimeout(timer);
      left.current = Math.max(0, left.current - (Date.now() - started));
    };
  }, [autoClose, paused, onClose, spot.tone, spot.title]);

  // Focus goes into the box and comes back to where it was; Escape closes; Tab stays inside.
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    const box = boxRef.current;
    (box?.querySelector<HTMLElement>("[data-autofocus]") ?? box)?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      } else if (e.key === "Tab" && box) {
        const items = [...box.querySelectorAll<HTMLElement>("a[href],button:not([disabled])")];
        if (items.length === 0) return;
        const first = items[0];
        const last = items[items.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener("keydown", onKey);
    const { overflow } = document.body.style;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = overflow;
      before?.focus?.();
    };
  }, [onClose]);

  const actions = spot.actions?.length ? spot.actions : [{ label: spot.tone === "error" ? "Got it" : "Great", primary: true }];
  const needsYou = spot.tone === "error" || spot.tone === "attention";

  return (
    <div className={`fixed inset-0 z-[80] grid place-items-center overflow-y-auto p-3 sm:p-4 ${leaving ? "spot-leave" : ""}`}>
      {/* A plain dim layer (a blur over the whole page made the box stutter as it came in). */}
      <button type="button" aria-label="Close" tabIndex={-1} onClick={onClose} className="spot-fade absolute inset-0 cursor-default bg-slate-950/55" />

      <section
        ref={boxRef}
        tabIndex={-1}
        role={needsYou ? "alertdialog" : "dialog"}
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={textId}
        onMouseEnter={() => setPaused(true)}
        onMouseLeave={() => setPaused(false)}
        onKeyDown={(e) => e.key !== "Escape" && setPaused(true)}
        className={`spot-in relative w-full max-w-[520px] overflow-hidden rounded-3xl bg-white ring-1 ring-black/5 outline-none sm:rounded-[28px] ${tone.glow}`}
      >
        {/* The coloured band with moving rings and the big icon. */}
        <div className={`relative h-28 overflow-hidden bg-gradient-to-br sm:h-36 ${tone.band}`}>
          <svg aria-hidden className="absolute inset-0 size-full" preserveAspectRatio="none" viewBox="0 0 400 160">
            <circle cx="60" cy="30" r="46" fill="rgba(255,255,255,0.12)" />
            <circle cx="350" cy="120" r="70" fill="rgba(255,255,255,0.1)" />
            <path d="M0 120 Q100 90 200 120 T400 115 V160 H0Z" fill="rgba(255,255,255,0.14)" />
          </svg>
          {spot.tone === "success" && <Confetti key={spot.title} />}
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="absolute top-3 right-3 grid size-10 place-items-center rounded-full bg-white/25 text-white transition hover:bg-white/40"
          >
            <X aria-hidden className="size-5" />
          </button>
          {total > 1 && (
            <span className="absolute top-4 left-4 rounded-full bg-white/25 px-2.5 py-1 text-xs font-bold text-white">
              {position} of {total}
            </span>
          )}
        </div>

        {/* The WatchDog itself, half over the band: it works while the action runs, then wears the result as a badge. */}
        <div className="relative z-10 -mt-[52px] grid place-items-center sm:-mt-[62px]">
          <div className={`spot-medal relative grid size-[104px] place-items-center rounded-full bg-white shadow-[0_18px_40px_-12px_rgba(15,23,42,0.5)] sm:size-[124px] ${spot.tone === "error" ? "shake" : ""}`}>
            {/* One soft ring, only while it works or needs you (three rings at once were part of what made it stutter). */}
            {(spot.busy || spot.tone === "attention") && (
              <span aria-hidden className={`spot-ripple absolute inset-0 rounded-full bg-gradient-to-br ${spot.busy ? "from-indigo-500 to-sky-500" : tone.medal}`} />
            )}
            <span className="relative">
              <WatchDogLoader size={96} calm={!spot.busy} className="drop-shadow-none sm:hidden" />
              <WatchDogLoader size={112} calm={!spot.busy} className="hidden drop-shadow-none sm:block" />
            </span>
            <span
              key={`${spot.tone}-${spot.busy ? 1 : 0}`}
              className={`pop-in absolute -right-1 -bottom-1 grid size-11 place-items-center rounded-full bg-gradient-to-br text-white shadow-lg ring-4 ring-white ${spot.busy ? "from-indigo-500 to-sky-500" : tone.medal}`}
            >
              {spot.busy ? (
                <span className="spin size-5 rounded-full border-[3px] border-white/40 border-t-white" aria-hidden />
              ) : (
                <tone.Icon aria-hidden strokeWidth={3} className={`size-6 ${spot.tone === "attention" ? "bell-swing" : "spot-icon"}`} />
              )}
            </span>
          </div>
        </div>

        <div className="px-5 pt-4 pb-5 text-center sm:px-8 sm:pb-6">
          <p className={`text-xs font-extrabold tracking-[0.18em] uppercase ${spot.busy ? "text-indigo-700" : tone.text}`}>{spot.busy ? "Working" : tone.word}</p>
          <h2 id={titleId} className="mt-1.5 text-xl font-extrabold tracking-tight text-slate-900 sm:text-[26px]">
            {spot.title}
          </h2>
          <p id={textId} className="mx-auto mt-2 max-w-[42ch] text-[15px] leading-relaxed text-slate-600">
            {spot.message}
          </p>
          {spot.busy && (
            <div className="mx-auto mt-4 h-2 max-w-xs overflow-hidden rounded-full bg-indigo-100" role="progressbar" aria-label="Working">
              <div className="indeterminate h-full w-2/5 rounded-full bg-gradient-to-r from-indigo-500 to-sky-400" />
            </div>
          )}
          {spot.detail && (
            <pre className="mt-4 max-h-44 overflow-auto rounded-2xl bg-slate-950 p-4 text-left font-mono text-[12.5px] leading-relaxed whitespace-pre-wrap text-slate-100 shadow-inner">
              {spot.detail}
            </pre>
          )}
          {spot.meta && <p className="mt-3 text-xs font-medium text-slate-500">{spot.meta}</p>}

          <div className="mt-6 flex flex-col-reverse gap-2.5 sm:flex-row sm:justify-center">
            {actions.map((action, index) => {
              const primary = action.primary ?? index === actions.length - 1;
              const cls = primary
                ? `inline-flex min-h-11 items-center justify-center rounded-2xl bg-gradient-to-r px-6 text-[15px] font-bold text-white transition hover:-translate-y-0.5 active:translate-y-0 ${tone.button}`
                : "inline-flex min-h-11 items-center justify-center rounded-2xl border border-slate-300 bg-white px-6 text-[15px] font-semibold text-slate-700 transition hover:border-indigo-300 hover:text-indigo-700";
              const done = () => {
                action.onClick?.();
                onClose();
              };
              return action.href ? (
                <Link key={action.label} href={action.href} onClick={done} className={cls} data-autofocus={primary || undefined}>
                  {action.label}
                </Link>
              ) : (
                <button key={action.label} type="button" onClick={done} className={cls} data-autofocus={primary || undefined}>
                  {action.label}
                </button>
              );
            })}
          </div>
          {total > 1 && (
            <button type="button" onClick={onCloseAll} className="mt-3 text-xs font-semibold text-slate-500 underline-offset-2 hover:text-indigo-700 hover:underline">
              Close all {total}
            </button>
          )}
        </div>

        {autoClose ? (
          <div className="h-1.5 bg-slate-100" aria-hidden>
            <div
              className={`spot-countdown h-full origin-left bg-gradient-to-r ${tone.band}`}
              style={{ animationDuration: `${autoClose}ms`, animationPlayState: paused ? "paused" : "running" }}
            />
          </div>
        ) : null}
      </section>
    </div>
  );
}

/** Small pieces that fly out from the icon when something worked. */
function Confetti() {
  const colours = ["#fde68a", "#ffffff", "#a5f3fc", "#fbcfe8", "#bbf7d0", "#c7d2fe"];
  return (
    <div aria-hidden className="absolute inset-x-0 bottom-0 grid place-items-center">
      {Array.from({ length: 12 }, (_, i) => {
        const angle = (i / 12) * Math.PI * 2;
        const distance = 90 + (i % 3) * 28;
        return (
          <span
            key={i}
            className="spot-confetti absolute rounded-sm"
            style={
              {
                width: i % 2 ? 6 : 9,
                height: i % 2 ? 10 : 6,
                background: colours[i % colours.length],
                "--dx": `${Math.cos(angle) * distance}px`,
                "--dy": `${Math.sin(angle) * distance * 0.7 - 30}px`,
                "--rot": `${(i * 47) % 360}deg`,
                animationDelay: `${(i % 4) * 40}ms`,
              } as React.CSSProperties
            }
          />
        );
      })}
    </div>
  );
}
