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
