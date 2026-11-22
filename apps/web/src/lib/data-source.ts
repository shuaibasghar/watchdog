/**
 * Where the dashboard gets its data.
 *
 * "mock" (the default): the in-memory demo data in `lib/mock`, good for showing every screen.
 * "live": real sites, status, metrics and incidents from Supabase (row level security applies).
 * Screens whose backend does not exist yet say so instead of showing demo data as if it were real.
 *
 * Written in full so Next.js can replace it at build time. Set it in `apps/web/.env` and restart
 * `npm run dev`.
 */
export const isLive = process.env.NEXT_PUBLIC_DATA_SOURCE === "live";
