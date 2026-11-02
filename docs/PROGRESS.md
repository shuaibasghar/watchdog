# WatchDog: Progress

Tracks what is done and what remains. Feature tags (Must / Should / Later) and phases come from [CONTEXT.md](CONTEXT.md). Update this file when work lands.

Last updated: 2 Nov 2026.

## Done

- [x] Phase 0: repo scaffold (directory tree, `.gitignore`, `.env.example`, README, requirements files)
- [x] Project context document (`docs/CONTEXT.md`)

## Remaining

### Phase 1: Supabase schema, collector, local compose, dashboard Overview
- [ ] [Must] Supabase migrations (sites, metrics, error_logs, incidents, agent_runs, agent_steps, commands, audit_log, api_policies, wa_messages; `tenant_id`, RLS)
- [ ] [Must] Collector: metrics (CPU, RAM, disk, steal), container status, response time, uptime
- [ ] [Must] Collector: Caddy log parsing, error logs, PII redaction, heartbeat
- [ ] [Should] SSL and domain expiry checks
- [ ] [Must] Local Docker Compose (demo site, Caddy, collector, api)
- [ ] [Must] Dashboard Overview with live charts (Supabase Realtime)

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
