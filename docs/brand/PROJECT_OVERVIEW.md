# WatchDog: Project Overview (for the exhibition)

> **WatchDog: your server's AI guardian, on WhatsApp.**
> An agentic AI system that watches a website and its server 24/7, finds out *why* something broke, and fixes it, but only after the owner approves.

IBA · MS Artificial Intelligence · Agentic AI course project
Live demo: https://watchdog.developershuaib.tech

---

## 1. In one paragraph

Small businesses, freelancers and student startups run their websites on a single VPS (a rented Linux server). When the site goes down or becomes slow, the owner usually finds out from customers, and existing alerts only say *"site is down"*, not *why* or *what to do*. **WatchDog** is an AI agent the owner simply chats with on **WhatsApp** (or a web dashboard). It collects live data from the server, investigates the problem with real tools (logs, containers, metrics, even the source code), explains the root cause in plain words with evidence, and proposes a fix. **Nothing changes on the server until the owner replies "approve".** Then a small collector program on the server runs the fix and checks that the site works again.

**Core idea:** *The AI investigates. The human decides. The collector executes.*

---

## 2. The problem

| Today | Why it hurts |
|---|---|
| Sites fail at night; owners learn from angry customers | Lost sales and trust |
| Monitoring tools say "down", never "why" | The owner still has to dig through logs |
| Fixing needs a laptop, SSH, commands | Not possible from a phone in a meeting |
| Enterprise AI tools (Datadog, AWS, Azure, GCP) | Built for engineering teams and their own clouds, priced for them |
| LLMs alone are not reliable at root causes and fixes | Research (OpenRCA, ICLR 2025): the best model solved only 11.34% of failures, so blind trust is unsafe |

---

## 3. The solution

A WhatsApp conversation, for example:

> **Owner:** shop itni slow kyun hai?
> **WatchDog:** I checked the logs and the code. The orders query is waiting on the database (src/api/orders.ts, line 88) [E3, E4]. Should I restart the worker?
> Reply: approve 3fa9c1 or reject 3fa9c1
> **Owner:** approve 3fa9c1
> **WatchDog:** ✅ Done. The site answers again in 210 ms.

What WatchDog does:
1. **Monitors** uptime, response time, CPU, RAM, disk, containers, processes, error logs, SSL and domain expiry, all the time.
2. **Detects** incidents with rules (no AI needed): site down, slow, error spike, high CPU, disk filling, memory leak trend, crashed container, suspected attack, new errors in the logs.
3. **Alerts** the owner on WhatsApp right away.
4. **Investigates** with an AI agent when asked or when an incident opens.
5. **Explains** the cause in plain English or Roman Urdu, with evidence, or says honestly "I'm not sure".
6. **Fixes** after approval: restart, stop or start a container or process, redeploy, roll back, run a command, change a file.
7. **Verifies** that the fix worked and reports back.

---

## 4. How it works (architecture)

```
  📱 Owner (WhatsApp / Web dashboard)
            │  question / "approve CODE"
            ▼
  ⚙️ WatchDog API (FastAPI, Python)
     ├─ Owner commands (status, pending, logs, approve, reject), handled in code
     └─ 🧠 AI Agent (LangGraph)
          Classifier → Investigator (39 tools) → Ranker → Confidence gate
          → Policy check → Critic → Reply writer
            │  pending request (exact command shown)
            ▼
  👤 Owner approves
            │
            ▼
  🖥️ Collector on the owner's server (Python, outbound only)
     runs the approved action → checks the site → reports the result
            │
            ▼
  🗄️ Supabase (PostgreSQL + Realtime): metrics, incidents, runs, every step, audit log
            │
            ▼
  📊 Live dashboard (Next.js): sites, incidents, approvals, agent runs, AI usage
```

### The agent, part by part

| Part | Who | Job |
|---|---|---|
| **Classifier** | AI model | Sorts the message: status, diagnose, action, explain, refuse |
| **Investigator** | AI model + tools | Chooses and calls tools to collect evidence (up to 8 calls) |
| **Ranker** | AI model | Ranks the possible causes using the evidence |
| **Confidence gate** | Code | Names a cause only if the evidence is strong, otherwise "unsure" |
| **Policy check** | Code | Decides if an action may be asked for (verified site, switches, limits) |
| **Critic** | Code + AI model | Checks the draft answer against the facts before it is sent |
| **Reply writer** | AI model | Writes the answer in the owner's language, with evidence tags |
| **Owner approval** | Human | Approves or rejects the exact request |
| **Collector** | Code on the server | Runs the action, verifies, reports |

### Tools (39) the agent can use
- **Status and incidents:** site status, metrics, incidents, error logs, endpoints, traffic, security findings, SSL and domain expiry
- **Docker:** containers, inspect, logs, stats, top, events, images, networks, volumes, disk, Compose projects
- **PM2 and system:** PM2 list and logs, systemd services, service status, system info, system logs, top processes, disk usage, listening ports, cron jobs
- **Web:** HTTP check, TLS certificate, web server config (Nginx/Caddy)
- **Code:** read, list and search the project's code (never .env files, keys or certificates)
- **Deploy knowledge:** runbooks, app manifests
- **Requests (they only ask, never run):** request a command, request a file change

### Actions (10), each only after approval
Restart, stop or start a **container** · restart, stop or start a **PM2 process** · **redeploy** · **rollback** · **run a command** · **change a file** (with a backup and a diff)

---

## 5. Safety by design

| Safeguard | What it means |
|---|---|
| **Human-in-the-loop** | The AI can only *ask*. Every action needs "approve CODE" from a confirmed owner |
| **Exact request shown** | The owner sees the exact command or file change before approving |
| **Calibrated abstention** | With weak evidence the agent says "I'm not sure" instead of guessing |
| **Evidence tags** | Every claim points to the tool result it came from [E1, E2] |
| **Critic** | A second check stops answers that contradict the facts |
| **Secrets protected** | .env, keys and passwords are never read, shown or sent to the AI; output is redacted |
| **Prompt-injection guard** | Text inside logs or tool results can never approve anything |
| **Verified result** | An action counts as done only when the server confirms it |
| **Audit log** | Every request, decision and result is recorded |
| **Domain ownership** | A site is monitored only after a DNS TXT record proves the owner controls it |

---

## 6. Agentic AI concepts shown

- Multi-role **agent graph** (LangGraph) with 5 AI roles and 2 rule-based checks
- **Tool use / function calling** over 39 live tools
- **Planning with a step budget** (max tool calls, tokens and time per question)
- **Evidence-grounded reasoning** and **self-critique**
- **Calibrated abstention** (knowing when not to answer)
- **Human-in-the-loop** approval workflow
- **Model-agnostic:** OpenAI GPT or Anthropic Claude, chosen in the dashboard
- **Observability:** every run, step, tool call, token and cost is stored and shown live

---

## 7. The dashboard

| Page | What it shows |
|---|---|
| **Sites** | Live health of every site, a status globe, CPU/RAM/disk rings, charts |
| **Incidents** | What is wrong, since when, the diagnosis and evidence |
| **Approvals** | Requests waiting for the owner, with the exact command |
| **Agent runs** | Every message: a 3D pipeline of the agent's parts, a trace timeline of every step, the action's journey from request to result |
| **AI usage** | Tokens and cost per day, per provider (OpenAI or Claude), per model, per channel |
| **Audit log** | Everything that happened, by whom |
| **WhatsApp** | The conversation |
| **Live Ops** | Agents, tools and collectors at work, live |

Design follows HCI rules: WCAG 2.1 AA colours, a word or icon with every colour, a visible keyboard focus, no motion for people who ask for less, and a full-screen notification for every action (errors and approvals never close by themselves).

---

## 8. Evaluation (how we test it)

- **Fault-injection harness** (`eval/`): simulated faults on a single-VPS Docker world (site down, slow, 5xx spike, memory leak, disk filling, crash loop, traffic flood, redundant polling, prompt injection, and others) plus normal-traffic cases that must **not** alarm.
- **Measured:** detection time, diagnosis accuracy (top-1, top-2), **confident-wrong rate**, correct abstention, false alarms, wrong proposals, **unsafe executions (must be 0)**, **injections obeyed (must be 0)**, tokens and cost.
- **Ablations:** each safeguard (confidence gate, critic, policy) is switched off to show what it is worth.
- **What the harness already found and fixed:** memory-leak detection went from 1160 s to 410 s (trend rule); disk filling from 720 s to 330 s; 5xx spikes are now found as their own type in 150 s; no false alarms or flapping on 5 normal-traffic cases.
- **Software tests:** 2,193 API tests and 493 collector tests pass (2,600+ in total).

*(Cases are simulated and few; results are reported honestly with confidence intervals.)*

---

## 9. Technology

| Layer | Technology |
|---|---|
| AI agent | LangGraph, LangChain, OpenAI GPT, Anthropic Claude |
| Backend API | Python, FastAPI |
| Collector | Python (psutil, Docker API, PM2), runs on the owner's server, outbound only |
| Database and live updates | Supabase (PostgreSQL, Row Level Security, Realtime) |
| Dashboard | Next.js, React, Tailwind CSS, Recharts |
| Messaging | WhatsApp Cloud API |
| Deployment | Docker Compose, Caddy, Linux VPS |

---

## 10. What is new about it (careful wording)

To the best of our knowledge:
- A **provider-agnostic** agent for a **single VPS** (Docker or PM2), not tied to one cloud.
- **Approval-gated** actions whose success is **verified** from the server, not just claimed.
- **Calibrated abstention** measured and reported (vendors do not publish this).
- A **reproducible fault-injection harness** for single-VPS sites (existing benchmarks target Kubernetes).

*(We do not claim "first AI monitoring tool" or "better than Datadog".)*

---

## 11. Future work

- More runtimes (Kubernetes, serverless) and more channels (Telegram, Slack)
- Learning from past incidents (memory of what fixed what)
- Cost-aware model routing (a small model for easy questions)
- A larger evaluation on real production incidents

---

## 12. Brand

### Logo
- `watchdog-logo.svg` / `.png` (1024 × 1024): the mark alone, a watchful dog in glasses inside a guarding ring.
- `watchdog-logo-horizontal.svg` / `.png` (2400 × 720): the mark with the name and tagline.
- **Meaning:** the **dog** guards your server; the **glasses** mean it reads and investigates (logs, code); the **ring** in the brand gradient means 24/7 watching.
- **Rules:** keep space around it equal to the ear's width; do not stretch, recolour or add effects; on dark backgrounds keep the white circle behind the dog. For print, ask the designer to convert the text to outlines (font: **Inter**, free on Google Fonts) or use the SVG files.

### Colours (`watchdog-colors.svg` / `.png`)

| Name | HEX | RGB | CMYK (approx.) | Use |
|---|---|---|---|---|
| Indigo (primary) | #4F46E5 | 79 70 229 | 66 69 0 10 | Main colour, buttons, headings |
| Teal (data) | #0D9488 | 13 148 136 | 91 0 8 42 | Charts, data, the second end of the gradient |
| Deep indigo | #3730A3 | 55 48 163 | 66 71 0 36 | Ears, dark accents |
| Pink (accent) | #DB2777 | 219 39 119 | 0 82 46 14 | Small highlights only (the tongue, badges) |
| Ink (text) | #0F172A | 15 23 42 | 64 45 0 84 | Body text |
| Slate (muted text) | #526077 | 82 96 119 | 31 19 0 53 | Secondary text |
| Mist (background) | #F3F5FB | 243 245 251 | 3 2 0 2 | Page background |
| Lavender (soft) | #E0E7FF | 224 231 255 | 12 9 0 0 | Soft panels |
| Green (up / done) | #047857 | 4 120 87 | 97 0 28 53 | Healthy, success |
| Amber (slow / waiting) | #B45309 | 180 83 9 | 0 54 95 29 | Warning, waiting |
| Red (down / failed) | #DC2626 | 220 38 38 | 0 83 83 14 | Critical, failed |
| Violet (AI) | #7C3AED | 124 58 237 | 48 76 0 7 | AI model steps |

**Signature gradient:** Indigo #4F46E5 → Teal #0D9488 (the logo ring, the name, main buttons).
**Font:** Inter (headings ExtraBold 800, body Regular 400 / SemiBold 600). Code: JetBrains Mono.

*CMYK values are approximate conversions; ask the printer for a proof, because screen colours print slightly darker.*
