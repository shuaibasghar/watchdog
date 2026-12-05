import { BouncingDots, WatchDogLoader } from "./loader";

/** Loading, error and empty states shared by the dashboard screens. */
export function Loading({ label = "Loading..." }: { label?: string }) {
  return (
    <div role="status" aria-live="polite" className="flex flex-col items-center gap-2 py-10 text-center">
      <WatchDogLoader />
      <p className="text-sm text-dim">
        {label.replace(/\.{3}$/, "")}
        <BouncingDots />
      </p>
    </div>
  );
}

/** The same loader filling the whole screen, for the moments before a page can be shown at all (login check, account check). */
export function ScreenLoading({ label = "Waking up WatchDog..." }: { label?: string }) {
  return (
    <main className="flex min-h-screen flex-1 items-center justify-center">
      <Loading label={label} />
    </main>
  );
}

export function LoadError({ message, onRetry }: { message?: string; onRetry?: () => void }) {
  return (
    <div role="alert" className="flex flex-col items-center gap-3 py-10 text-center">
      <p className="text-sm text-red-600 dark:text-red-400">{message ?? "Could not load this. Try again."}</p>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="rounded-xl border border-edge bg-white px-3 py-1.5 text-sm font-semibold text-slate-700 shadow-sm transition hover:-translate-y-0.5 hover:border-indigo-300 hover:text-indigo-700"
        >
          Try again
        </button>
      )}
    </div>
  );
}

export function Empty({ children }: { children: React.ReactNode }) {
  return (
    <div className="rise flex flex-col items-center gap-3 rounded-3xl border-2 border-dashed border-indigo-200 bg-white/60 p-8 text-center">
      <span className="float-a">
        <WatchDogLoader size={56} calm />
      </span>
      <p className="max-w-md text-sm text-slate-600">{children}</p>
    </div>
  );
}
