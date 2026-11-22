import { isLive } from "@/lib/data-source";

/**
 * A note shown only in live mode, on screens whose backend is not built yet, so demo data or an
 * empty list is never mistaken for the real thing.
 */
export function LiveNotice({ children }: { children: React.ReactNode }) {
  if (!isLive) return null;
  return (
    <p role="note" className="mb-4 rounded-xl border border-foreground/25 bg-foreground/5 p-3 text-sm">
      <strong>Not connected yet.</strong> {children}
    </p>
  );
}
