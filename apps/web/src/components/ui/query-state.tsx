/** Loading, error and empty states shared by the dashboard screens. */
export function Loading({ label = "Loading..." }: { label?: string }) {
  return (
    <p role="status" className="py-10 text-center text-sm opacity-60">
      {label}
    </p>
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
          className="rounded-lg border border-edge px-3 py-1.5 text-sm text-dim transition hover:border-cyan/40 hover:text-foreground"
        >
          Try again
        </button>
      )}
    </div>
  );
}

export function Empty({ children }: { children: React.ReactNode }) {
  return <p className="rounded-2xl border border-dashed border-foreground/25 p-8 text-center text-sm opacity-70">{children}</p>;
}
