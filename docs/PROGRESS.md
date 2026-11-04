# WatchDog: Progress

Tracks what is done and what remains. Feature tags (Must / Should / Later) and phases come from [CONTEXT.md](CONTEXT.md). Update this file when work lands.

Last updated: 4 Nov 2026.

## Done

- [x] Phase 0: repo scaffold (directory tree, `.gitignore`, `.env.example`, README, requirements files)
- [x] Project context document (`docs/CONTEXT.md`)
- [x] `apps/api/app/main.py` skeleton with `/health`
- [x] Demo site (`infra/demo-site/`) and `infra/docker-compose.yml` (host port 8081)
- [x] API config (`app/config.py`), Supabase client (`app/db/`), `GET /health/db`
- [x] Seed data (`supabase/seed.sql`): demo tenant and demo site; push with `supabase db push --include-seed`
- [x] `app/security.py` (token generate and SHA-256 hash), `app/deps.py` (token to site lookup), `POST /ingest` (metrics insert, retry-safe, `site_status` upsert). Auth and validation tested; end-to-end test with the demo token still to run by hand
- [x] Collector config (`collector/collector/config.py`; no Supabase keys, only API URL and token)
- [x] Collector system metrics (`collector/collector/metrics.py`): CPU, steal, iowait, RAM, disk. Handles Linux-only fields (null elsewhere), out-of-range values (clamped) and a bad disk path (disk null). Not yet unit-tested
- [x] Migrations applied to the linked Supabase project with `supabase db reset --linked`: `0001` tenants, `0002` sites, `0003` tenant_members (+ RLS helper), `0004` metrics, `0005` site_status (Realtime), `0006` metrics retention (pg_cron, 14 days), `0007` error_logs, `0008` incidents, `0009` agent_runs, `0010` agent_steps, `0011` commands, `0012` audit_log, `0013` api_policies, `0014` wa_messages
- [x] Migrations pushed later with `supabase db push`: `0015` `restart_pm2_process` in the action check, `0016` `metrics.cpu_iowait_percent`

## Remaining

### Phase 1: Supabase schema, collector, local compose, dashboard Overview
- [ ] [Must] API `GET /commands/next` and the command result endpoint (per-site token; collector never holds Supabase keys)
- [ ] [Must] Collector: site check (`is_up`, `http_status`, `response_time_ms`), sender loop for `POST /ingest` with retry, container status, uptime
- [ ] [Should] Unit tests for collector metrics and `/ingest` (auth, validation, duplicate retry)
- [ ] [Must] Collector: Caddy and Nginx log parsing, error logs, PII redaction, heartbeat
- [ ] [Must] Collector: PM2 process status (`pm2 jlist`), runtime and proxy detection per site
- [ ] [Must] Add `restart_pm2_process` to the policy allowlist and the collector executor
- [ ] [Should] SSL and domain expiry checks
- [ ] [Must] Local Docker Compose (demo site, Caddy, collector, api)
- [ ] [Must] Dashboard Overview: charts poll every 15 to 30 s, up/down status live via Realtime (`site_status`)

### Phase 2: WhatsApp
- [ ] [Must] Webhook verification, signature check, dedupe by message ID, sender
- [ ] [Must] Echo bot round trip
- [ ] [Should] Alert template message (submit for approval early)

### Phase 3: Read-only agent
- [ ] [Must] Rule-based incident detection with dedupe and cooldown
- [ ] [Must] LangGraph graph: intent, tool loop (max 5 steps), top-2 causes, confidence gate, "unsure"
- [ ] [Must] Read tools (status, metrics, error logs, containers, SSL/domain, deploys, API usage)
- [ ] [Must] Step/token caps and timeouts enforced in code
- [ ] [Must] Replies in English, Urdu and Roman Urdu
- [ ] [Must] Web chat with trace panel (SSE)

### Phase 4: Approval-gated actions
- [ ] [Must] Allowlist policy in backend and collector
- [ ] [Must] `interrupt()` approval flow with WhatsApp buttons and timeout
- [ ] [Must] `commands` poller and restart executor in collector
- [ ] [Must] Result verification before reporting success
- [ ] [Must] Audit log
- [ ] [Should] Redeploy and rollback

### Phase 5: Evaluation
- [ ] [Must] Fault-injection scripts
- [ ] [Must] Baselines B1, B2, B3 and ablations
- [ ] [Must] 12 cases x 3 runs, frozen before running
- [ ] [Must] Token, cost and CPU steal logging

### Phase 6: Deployment
- [ ] [Must] Contabo VPS hardening and deploy
- [ ] [Must] API hosting decision
- [ ] [Must] CI workflows (lint, pytest, build collector image)

### Phase 7: Optional
- [ ] [Should] API usage analysis (redundant polling)
- [ ] [Should] Onboarding auto-detection
- [ ] [Should] Dashboard audit log view

### Phase 8: Paper
- [ ] Manuscript draft

## Open decisions

- API host (VPS / Render Free / Render Starter)
- Supabase local vs cloud
- Final deadline and team names
