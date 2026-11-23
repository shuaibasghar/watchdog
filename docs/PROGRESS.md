# WatchDog: Progress

Tracks what is done and what remains. Feature tags (Must / Should / Later) and phases come from [CONTEXT.md](CONTEXT.md). Update this file when work lands.

Last updated: 5 Nov 2026.

## Done

- [x] Phase 0: repo scaffold (directory tree, `.gitignore`, `.env.example`, README, requirements files)
- [x] Project context document (`docs/CONTEXT.md`)
- [x] `apps/api/app/main.py` skeleton with `/health`
- [x] Demo site (`infra/demo-site/`) and `infra/docker-compose.yml` (host port 8081)
- [x] API config (`app/config.py`), Supabase client (`app/db/`), `GET /health/db`
- [x] Seed data (`supabase/seed.sql`): demo tenant and demo site; push with `supabase db push --include-seed`
- [x] `app/security.py` (token generate and SHA-256 hash), `app/deps.py` (token to site lookup), `POST /ingest` (metrics insert, retry-safe, `site_status` upsert). Auth and validation tested. Collector to local API with the demo token works end to end (HTTP 200 on every ingest, 5 Nov run); rows in `metrics` and `site_status` still to be checked in Supabase
- [x] Collector config (`collector/collector/config.py`; no Supabase keys, only API URL and token)
- [x] Collector system metrics (`collector/collector/metrics.py`): CPU, steal, iowait, RAM, disk. Handles Linux-only fields (null elsewhere), out-of-range values (clamped) and a bad disk path (disk null). Not yet unit-tested
- [x] Collector site check (`collector/collector/site_check.py`): `is_up`, `http_status`, `response_time_ms`. 2xx/3xx/4xx up, 5xx down; timeout, refused, DNS, TLS error, redirect loop and bad URL are down with no status. Body is not downloaded. Collector config only accepts http/https URLs. Tried against a local test server, no unit tests yet
- [x] Collector sender and program (`collector/collector/sender.py`, `main.py`; run with `python -m collector` from `collector/`). Fixed-rate loop with no drift, skips missed slots, never crashes on one bad cycle, stops cleanly on Ctrl+C or SIGTERM, reports bad settings without printing values. Samples that cannot be delivered are kept (up to 120, oldest dropped first) and resent in order; 401/403/422 are dropped with an error log, 429/5xx/network errors are retried. Tried against a fake API and against the real local API
- [x] Web project (`apps/web`): Next.js 16, React 19, TypeScript, Tailwind CSS 4, TanStack Query 5 with a query provider in the root layout, folder structure under `src/` (see `apps/web/README.md`). Type-check, lint and production build pass. No screens yet
- [x] Web login (W2, first half): `/login` page with email and password (Supabase Auth in the browser, session via supabase-js), `AuthGate` that sends logged-out users to `/login`, log out that clears the query cache, placeholder home screen. Type-check, lint and build pass; not yet tried in a browser with real keys
- [x] Hydration warning in the browser console: server HTML was checked and is stable, so the likely cause is a browser extension changing `<html>` or `<body>`; `suppressHydrationWarning` added on those two tags. If it still appears, open the page in a private window with extensions off and read the attribute diff in the message
- [x] Onboarding (W2, second half): after the first login a user who has not finished onboarding is sent to `/onboarding`, where they enter their name, WhatsApp number and organization name. `POST /onboarding` creates the tenant and owner membership (if the user has none) and saves the profile (migrations `0018` one owner tenant per user, `0019` `profiles`). Name and organization are trimmed and checked; the number must be E.164 with a country code (spaces, dashes and a leading 00 are accepted); a double submit or second tab gives 409, which the form treats as done; a lost race removes the new tenant; a user who already has a tenant (admin script) is only asked for the personal details. Also: CORS for `WEB_ORIGIN`, `lib/api-client.ts`. API logic tested with a fake database (39 checks); the screens are not yet tried in a browser with real keys
- [x] Dashboard screens with **dummy data** (W3 to W9): app shell with menu (Sites, Incidents, Approvals with a pending badge, Settings; the menu is fixed while the page scrolls) behind login and onboarding; sites overview with stat cards and three comparison charts (response time per site, current load, incidents per day); "Scan now" on a site and "Scan all" on the overview re-check on demand and report the result in a toast; add-site flow (domain, DNS TXT record with copy buttons, verify, collector token shown once with a ready `.env`); site detail with status, CPU/RAM/disk/reply cards, four Recharts charts with a 1h/6h/24h/7d range, containers or PM2 processes and recent errors; incidents list (filter) and detail with the agent trace; approvals (approve asks twice, reject, expiry, history, audit log); chat as a widget fixed at the bottom left of every screen (conversation kept while open or closed, "How was this answered?" shows the trace); settings (profile, per-site actions switch that is off by default, token rotation, remove site). Error and success boxes use the toast component. All data comes from `src/lib/mock/db.ts` (in memory, resets on reload) through the hooks in `src/features/dashboard/hooks.ts`: **to go real, replace the bodies of those hooks with `apiFetch` or Supabase reads; the screens do not change.** Type-check, lint and `next build` pass; not yet clicked through in a browser
- [x] Dashboard v2 (dummy data): five site states (Up, Down, Degraded, Unknown, Unverified; a quiet collector gives **Unknown, never Down**); site cards with "Collector: online, 12s ago", uptime 24h, SSL and domain expiry (warning under 14 days) and, on Down or Degraded sites, an incident box with the likely cause, evidence count, confidence and "View diagnosis" (when the agent is unsure it says so); approvals answered inline on the overview (action, site, why, countdown, Approve with confirm, Reject, "Approved via WhatsApp" in history); incident markers (red band, opened and resolved lines) on the charts; "Live" dot with "Updated Ns ago" and a "Connection lost" state; recent activity feed; loading, empty and error states on tiles and charts; site detail with incident timeline, agent trace, redaction note and Restart/Redeploy/Rollback buttons that only create approval requests (blocked unless actions are on and the target is on the site allowlist); chat widget knows the current site, has suggested prompts and a "Tools used" line; settings with people and roles (owner/viewer), alert limits, approval timeout, quiet hours and a per-site allowlist; add-site asks for Docker or PM2 and Caddy, Nginx or none. Demo data includes a Degraded site with an "unsure" diagnosis, an SSL certificate expiring in 10 days, and a site with a quiet collector. Real WhatsApp approvals will reach the screen through the 10 second refresh now and Supabase Realtime later. Not done yet: audit log page in the menu, incident cost/tokens, site search, public status page, API usage section
- [x] Dashboard v3 (dummy data), closing the gaps against the product description: **WhatsApp number verification** (Settings: ask for a 6 digit code, type it, resend after 30 s, expires after 10 min, locks after 5 wrong tries; each person in the list has a Verified badge); **WhatsApp page** (a phone-style preview built from the live demo data: alerts, approval requests with Approve/Reject buttons that really approve "via WhatsApp" and update the dashboard, expiry and result messages, STATUS / WHY / HELP commands, who gets what, safety rules; approving is refused until the owner number is verified); **suspected traffic attack** (new incident type with a medium-confidence diagnosis, five evidence steps, a "What you can do" advice list, a requests-per-second chart, and the agent says it never blocks anything); **Audit log page** in the menu (filter by agent, owners, system, and search); **expired request** demo (a request that nobody answered, and a pending one that expires on screen with its buttons switched off); **live charts** (points no longer re-roll: each point depends only on its minute, the charts refresh every 10 s and new points appear on the right, with a Live indicator); **viewer role** (a demo switch in the menu: viewers cannot approve, add sites, ask for actions or change settings, and see a read-only banner). The role switch is demo only: the real role comes from `tenant_members` and the API must refuse viewer writes too. Sign up is not part of this step
- [x] Backend step 1, **rule engine** (`apps/api/app/rules/`): pure rules for site down, slow response, high CPU, high memory and disk pressure with open and close limits that differ (no flapping), run after every stored sample in `/ingest`; incident store with database-level dedupe (a lost race is not an error); a timer in the API (every 30 s) that opens `collector_offline` for silent collectors and closes it when a sample arrives; migration `0020` (more incident types and a `severity` column). 38 pytest tests (rules, store, silence check, `/ingest` wiring) pass, and a deliberately changed limit makes the tests fail. **Migration 0020 must be pushed** (`supabase db push`) before the engine can open incidents. Note: pytest 9.2.0 crashes on Python 3.10.0 (dataclass `slots` bug); the tests were run with pytest 8.4.2 (`pip install "pytest<9"` or use Python 3.10.1 or newer)
- [x] Backend step 2, **dashboard reads real data** (`NEXT_PUBLIC_DATA_SOURCE=live` in `apps/web/.env`; the default stays the demo data): sites, status, charts and incidents come from Supabase with row level security (`lib/live/api.ts`, pure mapping in `lib/live/mappers.ts`); status rules: not verified, then a silent collector is **Unknown (never Down)**, then the rule engine's incidents give Down (`site_down`) or Degraded (`slow_response`), and one failed check is not Down yet; charts use a database function `site_metric_series` (migration `0021`, security invoker so RLS applies, buckets in SQL because PostgREST returns at most 1000 rows); site page shows 24 hour uptime; Supabase Realtime on `site_status` and `incidents` refreshes the screens at once; rule-only incidents have no diagnosis yet and say "Not diagnosed yet" instead of pretending the agent looked (the diagnosis type is now nullable); screens without a backend yet (approvals, audit log, settings, WhatsApp, chat, actions, scan, add site) show a "Not connected yet" note, are empty, or refuse with a clear message, and never show demo data as real; `apps/api/scripts/create_demo_site.py` gives a user a working demo site and a collector token. Checks: 45 mapping checks (`npm run check:live` in `apps/web`), 6 script tests (44 API tests in total), `tsc`, `eslint` and `next build` pass. **Migration 0021 must be pushed** (the SQL was not run against a database here). Not yet checked in a browser with real data
- [x] Backend step 3, **add site with the real API** (live mode): `POST /sites` now also takes `runtime` (docker or pm2) and `proxy` (caddy, nginx or none) and saves them in `sites.settings` (anything else is a 422); the dashboard's Add site calls `POST /sites`, shows the TXT record from `domain_verifications`, and Verify calls `POST /sites/{id}/verify`: a missing record or a failed DNS lookup gets its own message, a quick second check shows the API's "wait N seconds", an expired record is replaced by a new one, and the collector token is shown once. Checks: 31 new API tests for add, challenge and verify (hostname rules, limit, duplicates, other accounts get 404, rate limit, attempt cap, token stored only as a hash, shown once, a hostname already verified by another account cannot be taken) and 5 new web checks; 75 API tests in total. Not checked: the real DNS lookup and a browser run (adding a site needs a domain you control). Still not connected: token rotation, removing a site, actions
- [x] Evaluation harness (Phase 5 groundwork, `eval/`): 21 cases in `cases.yaml` covering the 7 groups of the plan; deterministic simulated faults (`faults/simulated.py`: crash, database down, slow endpoint, 5xx spike, CPU burn, memory leak, disk fill, silent collector, redundant polling, plus normal days, blips and a CPU hovering at the limit); case freezing by hash (`--freeze`, then a changed case is refused); mean and 95% confidence interval over 3 seeded runs; **baseline B2 runs the real rule engine** and reports found, exact type, time to detect, time to clear, false alarms and flaps, written to `eval/results/` with `simulated: true`. 37 new tests (112 API tests in total), including one that caught a real flaw (a fault used the background's random numbers, so the same seed did not give the same background). First development run: 24 of 27 fault runs found, 21 exact, no false alarms on normal traffic; gaps shown: memory leak found late (about 19 min), no `error_spike` rule, no polling rule. The cases are **not frozen yet**: freeze them (`python -m eval.runners.rules_baseline --freeze`) before the results that count
- [x] Rule engine v2 (fixes the gaps the harness showed): **`error_spike`** (at least 4 of the last 10 checks failed and the run alternates, so a flaky site is told apart from an outage that just ended; a site whose last checks all failed stays `site_down`) and a **trend rule for memory and disk** (a clean upward line over 12 checks, already high, and the 95% target reachable within 20 minutes for memory or 6 hours for disk; the over-the-limit rule wins; an incident is not closed in the middle of a climb). B2 development run: all 24 detected runs now have the exact type, memory leak found in 410 s (was 1160 s), disk 330 s (was 720 s), 5xx spike 150 s, still no false alarms or flapping on normal traffic; only redundant API polling is still missed. 21 new rule tests (130 API tests in total) and mutation checks (turning off the alternation, the r squared check or the floor each makes a test fail)
- [x] Agent foundation, step 1 (**read tools, policy, redaction**; no LLM yet): four read tools (`get_status`, `get_metrics`, `get_error_logs`, `get_incidents`) with typed arguments, a registry that never raises (`run_tool`) and function-calling schemas; tools take no site or tenant id (the code supplies both, every query filters by both, and an attempt to pass one is refused); log text is redacted, cleaned, capped, marked untrusted and checked for injected instructions (`app/redact.py`); the site state logic is mirrored in Python (`app/site_state.py`, same as the dashboard); the **action policy** (`app/policy/`): allowlist of four actions, site verified and actions switched on, runtime match, plain target name on the site's allowed list, no parameters, no duplicates, cooldown and a daily limit, answer no by default. 161 new tests (291 API tests in total). Mutation checks: removing the target allowlist, the target format check, the actions-off check, the line cap, or any one of the three tenant filters each makes a test fail (one tenant filter was not caught at first, so a test was added). Not built yet: the agent graph (needs the LLM), the collector's own redaction, container and PM2 status, commands endpoints
- [x] Agent graph (LangGraph, **read-only**): classify, clarify, refuse, tool loop (max 5 calls), rank top-2 causes from a fixed list, a **confidence gate in code** (evidence ids must be real, the model's own confidence is not trusted, a silent collector is reported as a limit, "unsure" is a normal answer), token budget and clock, a plain fallback reply when the model cannot be used, runs and steps saved with tokens and cost (migration `0022`), and `scripts/ask_agent.py` to try it on your own site with your `OPENAI_API_KEY`. 82 new tests with a scripted model (373 API tests in total); 9 mutation checks (evidence not validated, silent-collector override, confidence floor, the evidence rule for "high", the tool cap, the repeat guard, the budget, log text passed to the writer, the destructive-request screen) each make a test fail, and the tests found two real bugs while writing them (the step limit and the budget were not reported as outcomes). **The real model has not been called in any test**: run `ask_agent` once with your key before relying on it. Not built yet: actions, approval, the web chat endpoint, WhatsApp, the B1 and B3 runners
- [x] `apps/api/scripts/create_user.py`: creates a confirmed user directly (password asked without echo; `--tenant-name` also creates a tenant they own). Run from `apps/api` with `python -m scripts.create_user --email ...`. Only its input checks were run; creating a real user was not tried
- [x] Site ownership (multi-tenant): migration `0017` (site `hostname`, `status`, verification fields, `domain_verifications`), `app/hostnames.py` (rejects URLs, ports, IPs, localhost, internal and reserved names, wildcards), `app/dns_verify.py` (TXT lookup, handles split strings, missing records, DNS failures), `app/sites.py` (`POST /sites`, `/challenge`, `/verify`), `get_current_user` (Supabase login), `/ingest` accepts only active sites. Logic tested with a fake database and fake DNS (61 checks) plus one real lookup. Not yet tested with a real login or a real DNS record
- [x] Migrations applied to the linked Supabase project with `supabase db reset --linked`: `0001` tenants, `0002` sites, `0003` tenant_members (+ RLS helper), `0004` metrics, `0005` site_status (Realtime), `0006` metrics retention (pg_cron, 14 days), `0007` error_logs, `0008` incidents, `0009` agent_runs, `0010` agent_steps, `0011` commands, `0012` audit_log, `0013` api_policies, `0014` wa_messages
- [x] Migrations pushed later with `supabase db push`: `0015` `restart_pm2_process` in the action check, `0016` `metrics.cpu_iowait_percent`

## Remaining

### Phase 1: Supabase schema, collector, local compose, dashboard Overview
- [ ] [Must] API `GET /commands/next` and the command result endpoint (per-site token; collector never holds Supabase keys)
- [ ] [Must] Collector: container status, uptime
- [ ] [Must] Site check hardening: `trust_env=False`, tri-state `is_up` (unknown when the collector itself cannot check), `error_kind` (needs a migration), a total deadline for the whole check. Timing split and async are later
- [ ] [Should] Unit tests for collector metrics and `/ingest` (auth, validation, duplicate retry)
- [ ] [Must] Collector: Caddy and Nginx log parsing, error logs, PII redaction, heartbeat
- [ ] [Must] Collector: PM2 process status (`pm2 jlist`), runtime and proxy detection per site
- [ ] [Must] Add `restart_pm2_process` to the policy allowlist and the collector executor
- [ ] [Should] SSL and domain expiry checks
- [ ] [Must] Local Docker Compose (demo site, Caddy, collector, api)
- [ ] [Must] Dashboard, built in small sections (reads from Supabase via RLS, writes through the API; charts poll every 15 to 30 s, up/down status live via Realtime on `site_status`):
  - [x] W1 Foundation: app shell, API client, Supabase client, env
  - [ ] W2 Sign up page (login and onboarding are done; users are created with the script until then)
  - [~] W3 Add site, show the TXT record with copy buttons, verify, show the collector token once (screen done with dummy data; real endpoints `POST /sites`, `/challenge`, `/verify` already exist in the API, so this one can be connected first)
  - [~] W4 Sites list and site overview: up/down badge, last seen, CPU/RAM/disk, response time (dummy data)
  - [~] W5 Metrics charts (Recharts) with a time range (dummy data)
  - [~] W6 Incidents list and detail (real incidents are readable in live mode; the diagnosis and trace come with the agent)
  - [~] W7 Chat widget with trace (screen done with dummy data; backend after the agent)
  - [~] W8 Approvals, commands and audit log (dummy data)
  - [~] W9 Settings: token rotation, phone verification, actions opt-in (screen done with dummy data except phone verification)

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

### Phase 4b: Accounts and site onboarding (multi-tenant, decided 5 Nov 2026)
- [ ] [Must] Supabase Auth sign up and log in in the web app
- [x] Migration `0017`: `sites.hostname`, `status`, `verified_at`, `verification_method`; `domain_verifications` table
- [x] Add-site endpoint with hostname validation; the site starts `pending_verification`
- [x] DNS TXT verification (`_watchdog.<hostname>` = `watchdog-verify=<token>`): token expiry, rate-limited attempts
- [ ] [Must] Re-check the TXT record periodically and suspend the site if it disappears (needs a scheduled job)
- [x] Collector token issued only after verification, shown once, stored hashed
- [ ] [Must] Collector token rotation (a lost token cannot be shown again)
- [ ] [Must] Owner phone verification by WhatsApp code
- [ ] [Must] Per-tenant limits (sites, verification attempts, API calls, LLM tokens, WhatsApp messages)
- [ ] [Must] SSRF guard for server-side fetches of user hostnames
- [ ] [Must] RLS write rules and tenant isolation tests
- [ ] [Must] Actions opt-in per site setting (off by default)
- [x] Admin-created sites (the demo seed) skip verification and are marked `verification_method = admin`
- [x] Create a tenant and membership on first login (onboarding)
- [ ] [Must] Web UI for sign up and the add-site flow (sections W2 and W3 above)
- [x] CORS on the API for the web origin (`WEB_ORIGIN`, default http://localhost:3000)
- [ ] [Must] End-to-end test with a real Supabase login and a real DNS record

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
