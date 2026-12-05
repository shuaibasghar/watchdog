import { isLive } from "@/lib/data-source";

/**
 * Shown on every screen when the dashboard is NOT in live mode. Everything on the screen is made-up data that resets on
 * reload, which is easy to forget when it looks like a real site.
 */
export function DemoBanner() {
  if (isLive) return null;
  return (
    <p role="note" className="rise mb-4 rounded-2xl border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
      <strong>Demo data.</strong> These sites, incidents and numbers are made up and reset when the page is reloaded. To see your
      own sites, add <code className="rounded bg-foreground/10 px-1">NEXT_PUBLIC_DATA_SOURCE=live</code> to
      <code className="mx-1 rounded bg-foreground/10 px-1">apps/web/.env</code> and restart <code className="rounded bg-foreground/10 px-1">npm run dev</code>.
    </p>
  );
}
