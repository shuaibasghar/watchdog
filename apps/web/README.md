# WatchDog web

Dashboard and chat for WatchDog. Next.js (App Router), TypeScript, Tailwind CSS 4, TanStack Query.

## Run

```
cd apps/web
cp .env.example .env.local   # then fill in the values
npm install
npm run dev                   # http://localhost:3000
```

The API must be running for anything that talks to it (`apps/api`, port 8000).

## Folders (under `src/`)

- `app/`: routes and layouts (Next.js App Router).
- `components/ui/`: small reusable pieces (buttons, badges, inputs).
- `components/layout/`: page shell (sidebar, header).
- `features/<name>/`: one folder per feature (auth, sites, metrics, ...) with its own API calls, query hooks and components.
- `lib/`: shared helpers (API client, Supabase client, env).
- `providers/`: React context providers (TanStack Query).
- `types/`: shared TypeScript types.

Reads use Supabase directly (protected by row level security). Writes go through the FastAPI backend.

## Demo data and live data

By default every screen shows demo data from `src/lib/mock`, so the whole product can be shown without a backend.
To see real data instead, add this to `apps/web/.env` and restart `npm run dev`:

```
NEXT_PUBLIC_DATA_SOURCE=live
```

Live mode reads sites, status, charts and incidents from Supabase (the database must have migrations up to `0021`),
and "Add site" uses the real API (`NEXT_PUBLIC_API_URL` must point to it, and the API must be running). Screens whose
backend is not built yet say "Not connected yet" or are empty.

Adding a site needs a real domain you control (you publish a DNS TXT record). To try the dashboard without one, run from
`apps/api`:

```
python -m scripts.create_demo_site --email you@example.com
```

Put the printed `COLLECTOR_TOKEN` in the repo `.env`, start the demo site (`docker compose` in `infra/`) and the
collector (`python -m collector` in `collector/`), and the site appears on the dashboard.

`npm run check:live` runs the checks for the code that turns database rows into dashboard data.

