# WatchDog

WatchDog is a WhatsApp-first monitoring and safe-action agent for single-VPS websites (Docker or PM2, behind Caddy or Nginx). It collects uptime, server metrics and error logs, detects incidents with plain rules, and uses a LangGraph agent to explain what is wrong and why (or say it is unsure). Restart, redeploy and rollback run only from a fixed allowlist and only after the owner approves, on WhatsApp or in the web chat.

##uvicorn app.main:app --reload --app-dir apps/api

## Folders

- `apps/api/`: FastAPI backend with the LangGraph agent, WhatsApp webhook, tools, policy and rules.
- `apps/web/`: Next.js dashboard and web chat.
- `collector/`: Python service that runs on the target VPS, pushes metrics and logs, and executes approved actions.
- `supabase/`: Database migrations (Postgres, Realtime).
- `infra/`: Docker Compose files and the Caddyfile.
- `eval/`: Fault injection scripts, runners and results for evaluation.
- `docs/`: Project context, progress tracking and other documentation.
- `.github/workflows/`: CI pipelines.

## Setup

Copy `.env.example` to `.env` and fill in the values. Never commit `.env`.

```
cp .env.example .env
```

See [docs/CONTEXT.md](docs/CONTEXT.md) for the full project context and [docs/PROGRESS.md](docs/PROGRESS.md) for what is done and what remains.
